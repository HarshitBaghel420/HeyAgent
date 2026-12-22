// The connection to the daemon: one long answer with everything that happens, and short requests back.

const KEY = "heyagent-key";
const SILENCE_MS = 25000; // the daemon says something at least every 10 seconds

const read = () => {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null; // storage is blocked in this browser
  }
};

export class Link {
  /** on: { event(ev), up(hello), down(), locked(why) } */
  constructor(on) {
    this.on = on;
    this.key = read();
    this.up = false;
    this.paused = false;
    this.wake = () => {};
    // Signed in on another page of this browser: this one can go on too.
    addEventListener("storage", (e) => e.key === KEY && e.newValue !== this.key && location.reload());
    addEventListener("online", () => this.wake());
    document.addEventListener("visibilitychange", () => this.resume());
    addEventListener("focus", () => this.resume());
  }

  resume() {
    if (document.visibilityState !== "visible") return;
    this.paused = false;
    this.wake();
  }

  async start() {
    const code = location.hash.slice(1);
    if (code) {
      history.replaceState(null, "", location.pathname);
      const answer = await this.post("/api/pair", { code }).catch(() => null);
      if (answer?.ok) {
        this.key = (await answer.json()).key;
        try {
          localStorage.setItem(KEY, this.key);
        } catch {} // then it is only signed in until this page closes
      } else if (!this.key) return this.on.locked("That link was used already or is too old.");
    }
    if (!this.key) return this.on.locked("");
    for (let wait = 500; ; wait = Math.min(3000, wait * 1.5)) {
      const status = await this.listen().catch(() => 0);
      if (status === 401) return this.on.locked("");
      if (status === 200) wait = 500;
      if (this.up) {
        this.up = false;
        this.on.down();
      }
      await new Promise((done) => {
        this.wake = done;
        if (!this.paused) setTimeout(done, wait);
      });
    }
  }

  /** Read events until the connection ends. */
  async listen() {
    const stop = new AbortController();
    let timer;
    const alive = () => {
      clearTimeout(timer);
      timer = setTimeout(() => stop.abort(), SILENCE_MS);
    };
    alive();
    try {
      const answer = await fetch("/api/events", { headers: { "X-HeyAgent-Key": this.key }, signal: stop.signal, cache: "no-store" });
      if (!answer.ok) return answer.status;
      const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) return answer.status;
        alive();
        const lines = (rest + value).split("\n");
        rest = lines.pop();
        for (const line of lines) if (line) this.take(JSON.parse(line));
      }
    } finally {
      clearTimeout(timer);
      stop.abort();
    }
  }

  take(ev) {
    if (ev.type === "replaced") this.paused = true; // too many pages open; go on when this one is looked at
    else if (ev.type === "hello") {
      this.up = true;
      this.on.up(ev);
    } else this.on.event(ev);
  }

  post(path, data) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(this.key && { "X-HeyAgent-Key": this.key }) },
      body: JSON.stringify(data),
    });
  }

  /** Send commands in order. False if HeyAgent didn't get them. */
  async send(...commands) {
    try {
      for (const command of commands) if (!(await this.post("/api/command", command)).ok) return false;
      return true;
    } catch {
      return false;
    }
  }
}
