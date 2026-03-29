"""
Multi-Client Online Quiz Client
Deliverable 1 — TCP + SSL/TLS
"""

import socket
import ssl
import threading
import sys

# ─── Configuration ────────────────────────────────────────────────────────────
HOST = "10.30.201.50"
PORT = 5555

# Set to True if using a CA-signed cert; False for self-signed dev cert
VERIFY_CERT = False

# ─── SSL context ──────────────────────────────────────────────────────────────
def create_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not VERIFY_CERT:
        # For self-signed certificates during development
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx

# ─── Network ──────────────────────────────────────────────────────────────────
def connect() -> ssl.SSLSocket:
    ctx = create_ssl_context()
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.settimeout(10)
    try:
        raw.connect((HOST, PORT))
    except ConnectionRefusedError:
        print(f"[ERROR] Cannot connect to {HOST}:{PORT}. Is the server running?")
        sys.exit(1)
    except OSError as e:
        print(f"[ERROR] Connection failed: {e}")
        sys.exit(1)

    conn = ctx.wrap_socket(raw, server_hostname=HOST)
    conn.settimeout(None)   # back to blocking after handshake
    print(f"[INFO] Connected to {HOST}:{PORT} over TLS "
          f"({conn.version()})")
    return conn

# ─── Threads ──────────────────────────────────────────────────────────────────
stop_event = threading.Event()

def receive(conn: ssl.SSLSocket):
    """Print everything the server sends."""
    while not stop_event.is_set():
        try:
            data = conn.recv(4096)
            if not data:
                print("\n[INFO] Server closed the connection.")
                stop_event.set()
                break
            text = data.decode(errors="replace")
            # Print server messages cleanly above the input prompt
            print(f"\r{text}", end="")
            # Re-print the prompt so it doesn't disappear
            print("> ", end="", flush=True)
        except (OSError, ssl.SSLError) as e:
            if not stop_event.is_set():
                print(f"\n[ERROR] Receive error: {e}")
            stop_event.set()
            break

def send(conn: ssl.SSLSocket):
    """Read stdin and send to server."""
    while not stop_event.is_set():
        try:
            msg = input("> ")
            if stop_event.is_set():
                break
            conn.sendall((msg + "\n").encode())
        except EOFError:
            # stdin closed (e.g. piped input ended)
            stop_event.set()
            break
        except (OSError, ssl.SSLError) as e:
            if not stop_event.is_set():
                print(f"\n[ERROR] Send error: {e}")
            stop_event.set()
            break
        except KeyboardInterrupt:
            print("\n[INFO] Disconnecting...")
            stop_event.set()
            break

# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    conn = connect()

    recv_thread = threading.Thread(target=receive, args=(conn,), daemon=True)
    send_thread = threading.Thread(target=send,    args=(conn,), daemon=True)

    recv_thread.start()
    send_thread.start()

    # Block until either thread signals done
    stop_event.wait()

    try:
        conn.shutdown(socket.SHUT_RDWR)
        conn.close()
    except OSError:
        pass

    print("\n[INFO] Connection closed. Goodbye!")
    sys.exit(0)

if __name__ == "__main__":
    main()
