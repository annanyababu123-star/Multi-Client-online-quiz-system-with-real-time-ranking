"""
Multi-Client Online Quiz — GUI Client
Deliverable 2 — GUI + Performance Evaluation + Optimization
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Features
  • TLS-secured connection (same as CLI client)
  • Real-time latency graph (canvas sparkline)
  • Per-question response-time history
  • Live leaderboard panel
  • Throughput counter (msg/s)
  • Answer input locked until a question is received
  • Auto-scroll terminal log
  • Graceful disconnect & reconnect
"""

import socket
import ssl
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import collections
import re

# ─── Configuration ────────────────────────────────────────────────────────────
HOST        = "127.0.0.1"
PORT        = 5555
VERIFY_CERT = False          # True for CA-signed cert

# ─── Theme ────────────────────────────────────────────────────────────────────
BG          = "#0d0f14"
BG2         = "#13161e"
BG3         = "#1a1e2a"
ACCENT      = "#00ffe7"      # neon cyan
ACCENT2     = "#7b61ff"      # purple
GREEN       = "#39ff87"
RED         = "#ff4f6a"
YELLOW      = "#ffd166"
TEXT        = "#c8d6e5"
TEXT_DIM    = "#4a5568"
FONT_MONO   = ("Courier New", 10)
FONT_MONO_L = ("Courier New", 12, "bold")
FONT_MONO_S = ("Courier New", 9)
FONT_TITLE  = ("Courier New", 18, "bold")


# ══════════════════════════════════════════════════════════════════════════════
#  Network layer
# ══════════════════════════════════════════════════════════════════════════════
class QuizConnection:
    def __init__(self, host, port, on_message, on_connect, on_disconnect):
        self.host          = host
        self.port          = port
        self.on_message    = on_message
        self.on_connect    = on_connect
        self.on_disconnect = on_disconnect
        self._conn         = None
        self._stop         = threading.Event()
        self._thread       = None

    def connect(self):
        self._stop.clear()
        ctx = ssl.create_default_context()
        if not VERIFY_CERT:
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        raw.settimeout(8)
        raw.connect((self.host, self.port))
        self._conn = ctx.wrap_socket(raw, server_hostname=self.host)
        self._conn.settimeout(None)
        self.on_connect(self._conn.version())
        self._thread = threading.Thread(target=self._recv_loop, daemon=True)
        self._thread.start()

    def _recv_loop(self):
        buf = ""
        while not self._stop.is_set():
            try:
                chunk = self._conn.recv(4096)
                if not chunk:
                    break
                buf += chunk.decode(errors="replace")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    self.on_message(line)
            except (OSError, ssl.SSLError):
                break
        self.on_disconnect()

    def send(self, text: str):
        if self._conn:
            try:
                self._conn.sendall((text + "\n").encode())
            except (OSError, ssl.SSLError) as e:
                self.on_disconnect()

    def close(self):
        self._stop.set()
        try:
            if self._conn:
                self._conn.shutdown(socket.SHUT_RDWR)
                self._conn.close()
        except OSError:
            pass


# ══════════════════════════════════════════════════════════════════════════════
#  Performance tracker
# ══════════════════════════════════════════════════════════════════════════════
class PerfTracker:
    MAX_SAMPLES = 60

    def __init__(self):
        self.latencies       = collections.deque(maxlen=self.MAX_SAMPLES)
        self.msg_timestamps  = collections.deque(maxlen=200)
        self.q_times         = []     # (q_num, latency_ms)
        self._q_start        = None
        self._q_num          = 0

    def question_received(self):
        self._q_start = time.time()
        self._q_num  += 1

    def answer_sent(self):
        if self._q_start:
            ms = (time.time() - self._q_start) * 1000
            self.latencies.append(ms)
            self.q_times.append((self._q_num, ms))
            self._q_start = None
            return ms
        return None

    def message_received(self):
        self.msg_timestamps.append(time.time())

    @property
    def throughput(self):
        now  = time.time()
        recent = [t for t in self.msg_timestamps if now - t < 1.0]
        return len(recent)

    @property
    def avg_latency(self):
        return sum(self.latencies) / len(self.latencies) if self.latencies else 0.0

    @property
    def min_latency(self):
        return min(self.latencies) if self.latencies else 0.0

    @property
    def max_latency(self):
        return max(self.latencies) if self.latencies else 0.0


# ══════════════════════════════════════════════════════════════════════════════
#  Latency sparkline canvas
# ══════════════════════════════════════════════════════════════════════════════
class LatencyGraph(tk.Canvas):
    def __init__(self, parent, tracker: PerfTracker, **kw):
        super().__init__(parent, bg=BG2, highlightthickness=1,
                         highlightbackground=ACCENT2, **kw)
        self.tracker = tracker
        self._after_id = None
        self._animate()

    def _animate(self):
        self._draw()
        self._after_id = self.after(250, self._animate)

    def _draw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 2 or h < 2:
            return

        data = list(self.tracker.latencies)

        # Grid lines
        for i in range(1, 4):
            y = int(h * i / 4)
            self.create_line(0, y, w, y, fill=BG3, width=1)

        # Label
        self.create_text(6, 6, anchor="nw", text="LATENCY (ms)",
                         fill=TEXT_DIM, font=FONT_MONO_S)

        if not data:
            self.create_text(w // 2, h // 2, text="awaiting data…",
                             fill=TEXT_DIM, font=FONT_MONO_S)
            return

        mn  = min(data)
        mx  = max(data) if max(data) != mn else mn + 1
        pts = []
        for i, v in enumerate(data):
            x = int(i / max(len(data) - 1, 1) * (w - 4)) + 2
            y = int((1 - (v - mn) / (mx - mn)) * (h - 24)) + 12
            pts.append((x, y))

        # Area fill
        poly = [2, h - 2] + [c for p in pts for c in p] + [pts[-1][0], h - 2]
        self.create_polygon(poly, fill="#00ffe720", outline="")

        # Line
        for i in range(1, len(pts)):
            self.create_line(pts[i-1][0], pts[i-1][1],
                             pts[i][0],   pts[i][1],
                             fill=ACCENT, width=2, smooth=True)

        # Latest dot
        if pts:
            x, y = pts[-1]
            self.create_oval(x-4, y-4, x+4, y+4, fill=ACCENT, outline="")

        # Stats
        stats = f"avg {self.tracker.avg_latency:.0f}ms  min {self.tracker.min_latency:.0f}ms  max {self.tracker.max_latency:.0f}ms"
        self.create_text(w - 4, h - 4, anchor="se", text=stats,
                         fill=ACCENT, font=FONT_MONO_S)


# ══════════════════════════════════════════════════════════════════════════════
#  Main App Window
# ══════════════════════════════════════════════════════════════════════════════
class QuizApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("◈ QUIZ CLIENT  ▸  DELIVERABLE 2")
        self.configure(bg=BG)
        self.geometry("1150x740")
        self.minsize(900, 600)
        self.resizable(True, True)

        self.tracker    = PerfTracker()
        self.connection = None
        self.can_answer = False
        self._name_sent = False
        self._q_num     = 0

        self._build_ui()
        self._start_stats_ticker()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ───────────────────────────────────────────────────────
    def _build_ui(self):
        # ── Title bar ─────────────────────────────────────────────────────────
        title_bar = tk.Frame(self, bg=BG, pady=10)
        title_bar.pack(fill="x", padx=16)

        tk.Label(title_bar, text="◈ QUIZ CLIENT", font=FONT_TITLE,
                 bg=BG, fg=ACCENT).pack(side="left")

        self.status_dot = tk.Label(title_bar, text="●", font=("Courier New", 14),
                                   bg=BG, fg=RED)
        self.status_dot.pack(side="left", padx=(12, 4))
        self.status_lbl = tk.Label(title_bar, text="DISCONNECTED",
                                   font=FONT_MONO, bg=BG, fg=RED)
        self.status_lbl.pack(side="left")

        self.tput_lbl = tk.Label(title_bar, text="THROUGHPUT: 0 msg/s",
                                 font=FONT_MONO_S, bg=BG, fg=TEXT_DIM)
        self.tput_lbl.pack(side="right")

        # ── Separator ─────────────────────────────────────────────────────────
        tk.Frame(self, bg=ACCENT, height=1).pack(fill="x", padx=16)

        # ── Main layout ───────────────────────────────────────────────────────
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=10)

        # Left: terminal + input
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)

        # Right panel
        right = tk.Frame(body, bg=BG, width=280)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        self._build_terminal(left)
        self._build_input_row(left)
        self._build_right_panel(right)

    def _build_terminal(self, parent):
        hdr = tk.Frame(parent, bg=BG3)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  SERVER FEED", font=FONT_MONO_S,
                 bg=BG3, fg=TEXT_DIM, pady=4).pack(side="left")
        tk.Frame(parent, bg=TEXT_DIM, height=1).pack(fill="x")

        self.terminal = scrolledtext.ScrolledText(
            parent, bg=BG2, fg=TEXT, font=FONT_MONO,
            insertbackground=ACCENT, relief="flat", bd=0,
            wrap="word", state="disabled", cursor="arrow"
        )
        self.terminal.pack(fill="both", expand=True, pady=(0, 6))

        # Tag colours
        self.terminal.tag_config("question", foreground=YELLOW,  font=("Courier New", 10, "bold"))
        self.terminal.tag_config("correct",  foreground=GREEN)
        self.terminal.tag_config("wrong",    foreground=RED)
        self.terminal.tag_config("board",    foreground=ACCENT2)
        self.terminal.tag_config("info",     foreground=TEXT_DIM)
        self.terminal.tag_config("timer",    foreground=ACCENT)
        self.terminal.tag_config("system",   foreground=ACCENT)

    def _build_input_row(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x")

        tk.Frame(row, bg=ACCENT, width=2).pack(side="left", fill="y")

        self.answer_var = tk.StringVar()
        self.answer_entry = tk.Entry(
            row, textvariable=self.answer_var,
            bg=BG3, fg=ACCENT, font=FONT_MONO_L,
            insertbackground=ACCENT, relief="flat", bd=8,
            disabledbackground=BG2, disabledforeground=TEXT_DIM,
            state="disabled"
        )
        self.answer_entry.pack(side="left", fill="x", expand=True)
        self.answer_entry.bind("<Return>", lambda e: self._send_answer())

        self.send_btn = tk.Button(
            row, text="SEND  ▶", font=FONT_MONO,
            bg=ACCENT, fg=BG, activebackground=GREEN, activeforeground=BG,
            relief="flat", bd=0, padx=14, pady=8,
            command=self._send_answer, state="disabled"
        )
        self.send_btn.pack(side="right")

        # Connect row below
        conn_row = tk.Frame(parent, bg=BG, pady=6)
        conn_row.pack(fill="x")

        tk.Label(conn_row, text="HOST:", font=FONT_MONO_S, bg=BG, fg=TEXT_DIM).pack(side="left")
        self.host_var = tk.StringVar(value=HOST)
        tk.Entry(conn_row, textvariable=self.host_var, bg=BG3, fg=TEXT,
                 font=FONT_MONO_S, relief="flat", bd=4, width=16).pack(side="left", padx=(2, 8))

        tk.Label(conn_row, text="PORT:", font=FONT_MONO_S, bg=BG, fg=TEXT_DIM).pack(side="left")
        self.port_var = tk.StringVar(value=str(PORT))
        tk.Entry(conn_row, textvariable=self.port_var, bg=BG3, fg=TEXT,
                 font=FONT_MONO_S, relief="flat", bd=4, width=7).pack(side="left", padx=(2, 12))

        tk.Label(conn_row, text="NAME:", font=FONT_MONO_S, bg=BG, fg=TEXT_DIM).pack(side="left")
        self.name_var = tk.StringVar(value="Player1")
        tk.Entry(conn_row, textvariable=self.name_var, bg=BG3, fg=TEXT,
                 font=FONT_MONO_S, relief="flat", bd=4, width=12).pack(side="left", padx=(2, 12))

        self.conn_btn = tk.Button(
            conn_row, text="CONNECT", font=FONT_MONO_S,
            bg=GREEN, fg=BG, activebackground=ACCENT, activeforeground=BG,
            relief="flat", bd=0, padx=10, pady=4,
            command=self._toggle_connect
        )
        self.conn_btn.pack(side="left")

    def _build_right_panel(self, parent):
        # ── Leaderboard ───────────────────────────────────────────────────────
        tk.Label(parent, text="LEADERBOARD", font=FONT_MONO,
                 bg=BG, fg=ACCENT2).pack(anchor="w", pady=(0, 4))
        tk.Frame(parent, bg=ACCENT2, height=1).pack(fill="x")

        self.board_frame = tk.Frame(parent, bg=BG2)
        self.board_frame.pack(fill="x", pady=(0, 12))
        self._board_labels = []

        # ── Latency graph ─────────────────────────────────────────────────────
        tk.Label(parent, text="RESPONSE GRAPH", font=FONT_MONO,
                 bg=BG, fg=ACCENT2).pack(anchor="w", pady=(0, 4))

        self.graph = LatencyGraph(parent, self.tracker, width=260, height=130)
        self.graph.pack(fill="x", pady=(0, 12))

        # ── Stats box ─────────────────────────────────────────────────────────
        tk.Label(parent, text="PERFORMANCE", font=FONT_MONO,
                 bg=BG, fg=ACCENT2).pack(anchor="w", pady=(0, 4))
        tk.Frame(parent, bg=ACCENT2, height=1).pack(fill="x")

        stats_frame = tk.Frame(parent, bg=BG2, padx=8, pady=8)
        stats_frame.pack(fill="x", pady=(0, 12))

        labels = [
            ("AVG LATENCY",   "avg_lbl"),
            ("MIN LATENCY",   "min_lbl"),
            ("MAX LATENCY",   "max_lbl"),
            ("ANSWERS SENT",  "ans_lbl"),
            ("QUESTIONS",     "q_lbl"),
            ("THROUGHPUT",    "tput2_lbl"),
        ]
        for title, attr in labels:
            row = tk.Frame(stats_frame, bg=BG2)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=title, font=FONT_MONO_S, bg=BG2, fg=TEXT_DIM,
                     width=14, anchor="w").pack(side="left")
            lbl = tk.Label(row, text="—", font=FONT_MONO_S, bg=BG2,
                           fg=ACCENT, anchor="e")
            lbl.pack(side="right")
            setattr(self, attr, lbl)

        # ── Per-question history ───────────────────────────────────────────────
        tk.Label(parent, text="Q HISTORY", font=FONT_MONO,
                 bg=BG, fg=ACCENT2).pack(anchor="w", pady=(0, 4))
        tk.Frame(parent, bg=ACCENT2, height=1).pack(fill="x")

        self.q_history = tk.Text(parent, bg=BG2, fg=TEXT, font=FONT_MONO_S,
                                 relief="flat", bd=0, height=8, state="disabled")
        self.q_history.pack(fill="x")
        self.q_history.tag_config("fast",  foreground=GREEN)
        self.q_history.tag_config("slow",  foreground=RED)
        self.q_history.tag_config("med",   foreground=YELLOW)

    # ── Periodic stats ticker ─────────────────────────────────────────────────
    def _start_stats_ticker(self):
        self._update_stats()

    def _update_stats(self):
        t = self.tracker
        self.avg_lbl.config(text=f"{t.avg_latency:.1f} ms")
        self.min_lbl.config(text=f"{t.min_latency:.1f} ms")
        self.max_lbl.config(text=f"{t.max_latency:.1f} ms")
        self.ans_lbl.config(text=str(len(t.latencies)))
        self.q_lbl.config(text=str(self._q_num))
        tput = t.throughput
        self.tput2_lbl.config(text=f"{tput} msg/s")
        self.tput_lbl.config(text=f"THROUGHPUT: {tput} msg/s")
        self.after(500, self._update_stats)

    # ── Terminal helpers ───────────────────────────────────────────────────────
    def _log(self, text: str, tag: str = ""):
        self.terminal.config(state="normal")
        stamp = time.strftime("%H:%M:%S")
        prefix = f"[{stamp}] "
        self.terminal.insert("end", prefix, "info")
        self.terminal.insert("end", text + "\n", tag)
        self.terminal.see("end")
        self.terminal.config(state="disabled")

    def _classify_and_log(self, line: str):
        line = line.strip()
        if not line:
            return
        if "Question" in line and "?" in line or "QUESTION:" in line:
            self._log(line, "question")
        elif line.startswith("✅"):
            self._log(line, "correct")
        elif line.startswith("❌") or line.startswith("⌛"):
            self._log(line, "wrong")
        elif "LEADERBOARD" in line or "╔" in line or "╚" in line or "╠" in line or "║" in line:
            self._log(line, "board")
        elif "⏱" in line or "remaining" in line or "TIMER:" in line:
            self._log(line, "timer")
        elif line.startswith("[") or "joined" in line or "Quiz" in line or "🎯" in line or "🏁" in line:
            self._log(line, "system")
        else:
            self._log(line)

    # ── Leaderboard parser ────────────────────────────────────────────────────
    def _try_parse_leaderboard(self, line: str):
        # Look for lines like: ║ 1. Alice         5 pts    42ms ║
        m = re.match(r"║\s+(\d+)\.\s+(\S+)\s+(\d+)\s+pts\s+(\S+)ms\s+║", line)
        if m:
            rank, name, score, lat = m.groups()
            return (int(rank), name, int(score), lat)
        return None

    def _update_leaderboard_entry(self, rank, name, score, lat):
        # Ensure we have enough label rows
        while len(self._board_labels) < rank:
            row = tk.Frame(self.board_frame, bg=BG2, pady=2)
            row.pack(fill="x")
            rank_l = tk.Label(row, width=3, font=FONT_MONO_S, bg=BG2, fg=TEXT_DIM, anchor="w")
            rank_l.pack(side="left", padx=(6, 2))
            name_l = tk.Label(row, width=14, font=FONT_MONO_S, bg=BG2, fg=TEXT, anchor="w")
            name_l.pack(side="left")
            score_l = tk.Label(row, width=5, font=FONT_MONO_S, bg=BG2, fg=GREEN, anchor="e")
            score_l.pack(side="left")
            lat_l = tk.Label(row, width=8, font=FONT_MONO_S, bg=BG2, fg=ACCENT2, anchor="e")
            lat_l.pack(side="right", padx=(0, 6))
            self._board_labels.append((rank_l, name_l, score_l, lat_l))

        rank_l, name_l, score_l, lat_l = self._board_labels[rank - 1]
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        rank_l.config(text=medals.get(rank, f"#{rank}"))
        name_l.config(text=name[:14])
        score_l.config(text=f"{score}pt")
        lat_l.config(text=f"{lat}ms")

    # ── Message handler ───────────────────────────────────────────────────────
    def _on_message(self, line: str):
        self.tracker.message_received()
        self.after(0, self._handle_message_ui, line)

    def _handle_message_ui(self, line: str):
        stripped = line.strip()

        # Name prompt
        if "Enter your name" in stripped:
            self._classify_and_log(stripped)
            if not self._name_sent:
                name = self.name_var.get().strip() or "Player"
                self.connection.send(name)
                self._name_sent = True
                self._log(f"→ Sent name: {name}", "system")
            return

        # Detect question
        if ("Question" in stripped and "/" in stripped) or "QUESTION:" in stripped:
            self._q_num += 1
            self.tracker.question_received()
            self._set_answer_enabled(True)

        # Leaderboard line
        entry = self._try_parse_leaderboard(stripped)
        if entry:
            rank, name, score, lat = entry
            self._update_leaderboard_entry(rank, name, score, lat)

        # Result feedback — log per-question history
        if stripped.startswith("✅") or stripped.startswith("❌"):
            ms_match = re.search(r"\((\d+)ms\)", stripped)
            ms = int(ms_match.group(1)) if ms_match else 0
            tag = "fast" if ms < 3000 else ("med" if ms < 8000 else "slow")
            self.q_history.config(state="normal")
            self.q_history.insert("end", f"Q{self._q_num}: {ms}ms {'✅' if '✅' in stripped else '❌'}\n", tag)
            self.q_history.see("end")
            self.q_history.config(state="disabled")

        self._classify_and_log(stripped)

    # ── Answer send ───────────────────────────────────────────────────────────
    def _send_answer(self):
        if not self.can_answer or not self.connection:
            return
        ans = self.answer_var.get().strip()
        if not ans:
            return
        ms = self.tracker.answer_sent()
        self.connection.send(ans)
        lat_str = f"  [{ms:.0f}ms]" if ms else ""
        self._log(f"→ Sent: {ans}{lat_str}", "system")
        self.answer_var.set("")
        self._set_answer_enabled(False)

    def _set_answer_enabled(self, enabled: bool):
        self.can_answer = enabled
        state = "normal" if enabled else "disabled"
        self.answer_entry.config(state=state)
        self.send_btn.config(state=state)
        if enabled:
            self.answer_entry.focus_set()

    # ── Connection callbacks ───────────────────────────────────────────────────
    def _on_connect(self, tls_version: str):
        self.after(0, self._set_connected_ui, tls_version)

    def _set_connected_ui(self, tls_version: str):
        self.status_dot.config(fg=GREEN)
        self.status_lbl.config(fg=GREEN, text=f"CONNECTED  ({tls_version})")
        self.conn_btn.config(text="DISCONNECT", bg=RED)
        self._log(f"TLS connection established ({tls_version})", "system")

    def _on_disconnect(self):
        self.after(0, self._set_disconnected_ui)

    def _set_disconnected_ui(self):
        self.status_dot.config(fg=RED)
        self.status_lbl.config(fg=RED, text="DISCONNECTED")
        self.conn_btn.config(text="CONNECT", bg=GREEN)
        self._set_answer_enabled(False)
        self._log("Connection closed.", "system")
        self.connection = None
        self._name_sent = False

    # ── Connect / disconnect toggle ────────────────────────────────────────────
    def _toggle_connect(self):
        if self.connection:
            self.connection.close()
            self._set_disconnected_ui()
            return

        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get().strip())
        except ValueError:
            messagebox.showerror("Error", "Invalid port number.")
            return

        self.connection = QuizConnection(
            host, port,
            on_message=self._on_message,
            on_connect=self._on_connect,
            on_disconnect=self._on_disconnect
        )
        self.tracker    = PerfTracker()
        self._q_num     = 0
        self._name_sent = False

        try:
            self.connection.connect()
        except (OSError, ssl.SSLError, ConnectionRefusedError) as e:
            messagebox.showerror("Connection Failed", str(e))
            self.connection = None

    # ── Window close ──────────────────────────────────────────────────────────
    def _on_close(self):
        if self.connection:
            self.connection.close()
        self.destroy()


# ──────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = QuizApp()
    app.mainloop()
