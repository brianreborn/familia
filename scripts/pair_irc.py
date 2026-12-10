#!/usr/bin/env python3
"""Optional IRC transcript for the router's pair mode (#980, #958).

Router.pair_transcript = IrcTranscript(desc).post  makes every pair turn show up in an IRC
channel, spoken by the role's own nick (writer / reviewer). desc is the dict that
irc_nexus.pair_transcript() returns (host, port, tls, fingerprint, channel, writer, reviewer,
password_file, password_key); None there means no transcript. Watching only: the pair loop
never waits on IRC, and an IRC failure is logged once and then ignored.
"""
import hashlib, json, socket, ssl, sys, threading, time

LINE_MAX = 400


class IrcTranscript:
    def __init__(self, desc, timeout=20.0):
        self.d, self.timeout, self.socks, self.lock, self.dead = desc, timeout, {}, threading.Lock(), False
        pw = None
        if desc.get("password_file"):
            with open(desc["password_file"], encoding="utf-8") as f:
                pw = json.load(f)[desc.get("password_key", "bots")]
        self.pw = pw

    def _connect(self, nick):
        s = socket.create_connection((self.d["host"], int(self.d["port"])), self.timeout)
        if self.d.get("tls"):
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            s = ctx.wrap_socket(s)
            fp = (self.d.get("fingerprint") or "").replace(":", "").lower()
            got = hashlib.sha256(s.getpeercert(binary_form=True)).hexdigest()
            if fp and got != fp:
                s.close(); raise ConnectionError("irc: server fingerprint mismatch")
        send = lambda l: s.sendall((l + "\r\n").encode("utf-8", "replace"))
        if self.pw:
            send("PASS " + self.pw)
        send(f"NICK {nick}"); send(f"USER familia 0 * :familia pair {nick}")
        buf, end, joined = b"", time.time() + self.timeout, False
        try:
            while time.time() < end:
                d = s.recv(4096)
                if not d:
                    break
                buf += d
                while b"\r\n" in buf:
                    line, buf = buf.split(b"\r\n", 1)
                    p = line.split()
                    if line.startswith(b"PING"):
                        s.sendall(b"PONG" + line[4:] + b"\r\n")
                    elif len(p) > 1 and p[1] == b"001" and not joined:
                        send("JOIN " + self.d["channel"]); joined = True
                    elif len(p) > 1 and p[1] == b"433":   # nick in use: take a suffixed one
                        nick += "_"; send(f"NICK {nick}")
                    elif len(p) > 1 and p[1] == b"366":   # end of NAMES: joined, messages land in order
                        return s
        except OSError:
            pass
        s.close(); raise ConnectionError("irc: no welcome from server")

    def _alive(self, s):
        """Answer the PINGs that arrived while the model was thinking; False if the server hung up."""
        s.setblocking(False)
        try:
            while True:
                d = s.recv(4096)
                if not d:
                    return False
                for line in d.split(b"\r\n"):
                    if line.startswith(b"PING"):
                        s.sendall(b"PONG" + line[4:] + b"\r\n")
                    elif line.startswith(b"ERROR"):
                        return False
        except (BlockingIOError, ssl.SSLWantReadError):
            return True
        except OSError:
            return False
        finally:
            s.setblocking(True); s.settimeout(self.timeout)

    def _say(self, nick, text):
        s = self.socks.get(nick)
        if s is None or not self._alive(s):   # idle past the ping timeout: reconnect once
            if s is not None:
                s.close()
            s = self.socks[nick] = self._connect(nick)
        for raw in text.splitlines() or [""]:
            for i in range(0, max(1, len(raw)), LINE_MAX):
                s.sendall(f"PRIVMSG {self.d['channel']} :{raw[i:i + LINE_MAX] or ' '}\r\n".encode("utf-8", "replace"))

    def post(self, entry):
        """Pair transcript hook: entry = {speaker, message{content, reasoning_content?}}."""
        if self.dead:
            return
        nick = self.d.get(entry["speaker"], entry["speaker"])
        m = entry["message"]
        try:
            with self.lock:
                if m.get("reasoning_content"):
                    self._say(nick, "<think> " + m["reasoning_content"] + " </think>")
                self._say(nick, m.get("content") or "")
        except (OSError, ConnectionError, ssl.SSLError) as e:
            self.dead = True
            print(f"graph-router: pair IRC transcript off: {e}", file=sys.stderr)

    def close(self):
        for s in self.socks.values():
            try:
                s.sendall(b"QUIT :done\r\n"); s.close()
            except OSError:
                pass
        self.socks = {}


def from_config(cfg_path=None, node_name=None):
    """The hook from the IRC nexus config, or None (no config, transcript off, or #958 not installed)."""
    try:
        import irc_nexus
    except ImportError:
        return None
    desc = irc_nexus.pair_transcript(cfg_path, node_name)
    return IrcTranscript(desc).post if desc else None
