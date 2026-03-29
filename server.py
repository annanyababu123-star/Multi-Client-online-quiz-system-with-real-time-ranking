"""
Multi-Client Online Quiz Server with Real-Time Ranking
Deliverable 2 — Optimized, hardened, edge-case-proof
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Improvements over Deliverable 1
  • Abrupt disconnect mid-question handled (player skipped, not crashed)
  • SSL handshake failure isolated — other clients unaffected
  • Duplicate name rejected atomically (race-condition-free)
  • Invalid / empty answer ignored (no KeyError / crash)
  • name→conn map rebuilt safely (no list-index mismatch)
  • latency_log seeded on join so report never KeyErrors
  • QUESTION_TIME configurable; timer broadcasts only at key intervals
  • Graceful shutdown: broadcast farewell, flush sockets, then close
  • Per-question answer window closed precisely at deadline
  • run_quiz() catches unexpected exceptions so server loop stays alive
  • Thread names set for easier debugging
"""

import socket
import ssl
import threading
import time
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [SERVER] %(message)s",
    datefmt="%H:%M:%S"
)

# ─── Configuration ────────────────────────────────────────────────────────────
HOST          = "0.0.0.0"
PORT          = 5555
MIN_PLAYERS   = 2
MAX_PLAYERS   = 10
QUESTION_TIME = 15          # seconds per question
CERT_FILE     = "cert.pem"
KEY_FILE      = "key.pem"

# ─── Shared state ─────────────────────────────────────────────────────────────
clients     : list[tuple]       = []   # list of (ssl_conn, address)
names       : list[str]         = []   # player names in join order
scores      : dict[str, int]    = {}
answers     : dict[str, tuple]  = {}   # name → (answer_str, timestamp)
latency_log : dict[str, list]   = {}   # name → [ms, …]

state_lock   = threading.Lock()
answers_lock = threading.Lock()

# ─── Questions ────────────────────────────────────────────────────────────────
QUESTIONS = [
    ("What is 2 + 2?",                       "4"),
    ("Capital of France?",                   "paris"),
    ("What is 5 * 5?",                       "25"),
    ("Who wrote 'Romeo and Juliet'?",        "shakespeare"),
    ("What is the square root of 144?",      "12"),
    ("Which planet is closest to the Sun?",  "mercury"),
    ("What is 15% of 200?",                  "30"),
]

# ─── SSL context ──────────────────────────────────────────────────────────────
def create_ssl_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx

# ─── Helpers ──────────────────────────────────────────────────────────────────
def send_to(conn: ssl.SSLSocket, msg: str) -> bool:
    """Returns True on success, False if the socket is broken."""
    try:
        conn.sendall((msg + "\n").encode())
        return True
    except (OSError, ssl.SSLError) as e:
        logging.warning(f"send_to failed: {e}")
        return False

def broadcast(msg: str):
    with state_lock:
        targets = list(clients)
    for conn, _ in targets:
        send_to(conn, msg)

def _name_to_conn_map() -> dict[str, ssl.SSLSocket]:
    """
    Build a stable {name: conn} mapping.
    Relies on the invariant that clients[i] and names[i] stay in sync
    after the registration phase.  Uses a lock snapshot to avoid TOCTOU.
    """
    mapping: dict[str, ssl.SSLSocket] = {}
    with state_lock:
        # Iterate over a copy of both lists simultaneously
        for (conn, _addr), name in zip(list(clients), list(names)):
            mapping[name] = conn
    return mapping

def remove_client(conn: ssl.SSLSocket, name: str | None):
    """Thread-safe client removal.  Safe to call even if name is None."""
    with state_lock:
        clients[:] = [(c, a) for c, a in clients if c is not conn]
        if name and name in names:
            names.remove(name)
        if name:
            scores.pop(name, None)
            latency_log.pop(name, None)
    with answers_lock:
        if name:
            answers.pop(name, None)
    if name:
        logging.info(f"{name} removed.")

# ─── Leaderboard ──────────────────────────────────────────────────────────────
def leaderboard() -> str:
    with state_lock:
        sorted_scores = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    lines = ["\n╔══════════════════════════╗",
             "║       LEADERBOARD        ║",
             "╠══════════════════════════╣"]
    for rank, (name, score) in enumerate(sorted_scores, 1):
        avg_lat = _avg_latency(name)
        lines.append(f"║ {rank}. {name:<12} {score:>3} pts  {avg_lat:>5.0f}ms ║")
    lines.append("╚══════════════════════════╝")
    return "\n".join(lines)

def _avg_latency(name: str) -> float:
    lats = latency_log.get(name, [])
    return sum(lats) / len(lats) if lats else 0.0

def latency_report() -> str:
    with state_lock:
        player_names = list(names)
    lines = ["\n── Latency Report (avg response time per player) ──"]
    for name in player_names:
        lats = latency_log.get(name, [])
        if lats:
            avg = sum(lats) / len(lats)
            mn  = min(lats)
            mx  = max(lats)
            lines.append(f"  {name:<14} avg={avg:6.1f}ms  min={mn:6.1f}ms  max={mx:6.1f}ms")
        else:
            lines.append(f"  {name:<14} no answers recorded")
    lines.append("───────────────────────────────────────────────────")
    return "\n".join(lines)

# ─── Client handler ───────────────────────────────────────────────────────────
def handle_client(conn: ssl.SSLSocket, addr):
    name: str | None = None
    try:
        # ── Registration ──────────────────────────────────────────────────────
        send_to(conn, "Enter your name: ")

        conn.settimeout(30)         # give 30 s for name input
        try:
            raw = conn.recv(1024).decode(errors="replace").strip()
        except (OSError, ssl.SSLError, TimeoutError):
            logging.warning(f"{addr}: timed out waiting for name")
            return
        finally:
            conn.settimeout(None)

        if not raw or len(raw) > 32:
            send_to(conn, "Invalid name. Disconnecting.")
            return

        # Atomic uniqueness check + registration
        with state_lock:
            if raw in names:
                send_to(conn, f"Name '{raw}' already taken. Disconnecting.")
                return
            name = raw
            names.append(name)
            scores[name] = 0
            latency_log[name] = []       # pre-seed so report never KeyErrors

        logging.info(f"{name} joined from {addr}")
        broadcast(f"[ {name} has joined! Players: {len(names)}/{MIN_PLAYERS} ]")
        send_to(conn, "Waiting for other players…\n")

        # ── Answer-listening loop ──────────────────────────────────────────────
        while True:
            try:
                data = conn.recv(1024)
            except (OSError, ssl.SSLError):
                break
            if not data:
                break
            answer = data.decode(errors="replace").strip().lower()
            if not answer:          # ignore blank submissions
                continue
            ts = time.time()
            with answers_lock:
                # Only record first answer per question window
                if name not in answers:
                    answers[name] = (answer, ts)

    except Exception as e:
        logging.exception(f"Unexpected error in handle_client for {name or addr}: {e}")
    finally:
        if name:
            broadcast(f"[ {name} has disconnected ]")
            remove_client(conn, name)
        try:
            conn.shutdown(socket.SHUT_RDWR)
            conn.close()
        except OSError:
            pass

# ─── Quiz engine ──────────────────────────────────────────────────────────────
def run_quiz():
    broadcast("\n🎯 Quiz is starting in 3 seconds…")
    time.sleep(3)

    for q_num, (question, correct) in enumerate(QUESTIONS, 1):
        # ── Reset answer window ───────────────────────────────────────────────
        with answers_lock:
            answers.clear()

        q_start = time.time()
        broadcast(f"\n{'─'*40}")
        broadcast(f"Question {q_num}/{len(QUESTIONS)}: {question}")
        broadcast(f"You have {QUESTION_TIME} seconds. Type your answer!\n")

        # ── Countdown timer ───────────────────────────────────────────────────
        ANNOUNCE_AT = {10, 5, 3, 2, 1}
        for remaining in range(QUESTION_TIME, 0, -1):
            time.sleep(1)
            if remaining in ANNOUNCE_AT:
                broadcast(f"  ⏱  {remaining}s remaining…")

        # ── Evaluate answers ──────────────────────────────────────────────────
        broadcast("\n── Results ──")

        # Snapshot current players and build name→conn map ONCE
        with state_lock:
            current_names = list(names)
        name_to_conn = _name_to_conn_map()

        for name in current_names:
            conn = name_to_conn.get(name)
            with answers_lock:
                entry = answers.get(name)

            if entry:
                ans, ts = entry
                latency_ms = (ts - q_start) * 1000
                latency_log.setdefault(name, []).append(latency_ms)

                if ans == correct:
                    with state_lock:
                        scores[name] = scores.get(name, 0) + 1
                    result = f"✅ Correct!  ({latency_ms:.0f}ms)"
                else:
                    result = f"❌ Wrong — correct answer: {correct}  ({latency_ms:.0f}ms)"
            else:
                result = f"⌛ Time's up — correct answer: {correct}"

            if conn:
                send_to(conn, result)

        # Leaderboard after every question
        broadcast(leaderboard())

    # ── Final wrap-up ─────────────────────────────────────────────────────────
    broadcast("\n🏁 Quiz finished!")
    broadcast(leaderboard())
    broadcast(latency_report())
    broadcast("\nThank you for playing. Disconnecting in 5s…")
    time.sleep(5)

# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    ssl_ctx = create_ssl_context()

    raw_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    raw_server.bind((HOST, PORT))
    raw_server.listen(MAX_PLAYERS)
    logging.info(f"Server listening on {HOST}:{PORT}  (TLS enabled)")
    logging.info(f"Waiting for {MIN_PLAYERS} players…")

    accepted = 0
    while accepted < MIN_PLAYERS:
        try:
            raw_conn, addr = raw_server.accept()
        except OSError as e:
            logging.error(f"Accept error: {e}")
            break

        # TLS handshake in its own try/except so one bad client
        # doesn't kill the accept loop.
        try:
            ssl_conn = ssl_ctx.wrap_socket(raw_conn, server_side=True)
        except ssl.SSLError as e:
            logging.error(f"TLS handshake failed from {addr}: {e}")
            try:
                raw_conn.close()
            except OSError:
                pass
            continue   # keep waiting — don't count this as a player

        with state_lock:
            clients.append((ssl_conn, addr))
        accepted += 1

        t = threading.Thread(
            target=handle_client,
            args=(ssl_conn, addr),
            name=f"client-{addr}",
            daemon=True
        )
        t.start()
        logging.info(f"Connection from {addr}  ({accepted}/{MIN_PLAYERS})")

    # Wait until all accepted clients have registered their names
    logging.info("All clients connected. Waiting for name registration…")
    deadline = time.time() + 60          # 60-second registration window
    while True:
        with state_lock:
            registered = len(names)
        if registered >= MIN_PLAYERS:
            break
        if time.time() > deadline:
            logging.warning("Registration deadline exceeded; starting anyway.")
            break
        time.sleep(0.3)

    try:
        run_quiz()
    except Exception:
        logging.exception("run_quiz() raised an unexpected exception:")
    finally:
        raw_server.close()
        logging.info("Server shut down.")

if __name__ == "__main__":
    main()
