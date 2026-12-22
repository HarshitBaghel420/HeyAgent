// The conversation: what you said, what the agents did and what they answered.

import { asDone, now } from "/model.js";

const LIMIT = 300; // messages kept on the page
const STEPS_SHOWN = 4;

export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

/** The agent's icon on a small disc in its color. */
export function chip(info) {
  const node = el("i", { className: "chip", title: info.label }, icon(info.icon));
  node.style.setProperty("--agent", info.color);
  return node;
}

const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

const lasted = (seconds) => (seconds < 60 ? `${seconds} s` : `${Math.round(seconds / 60)} min`);

// ------------------------------------------------------------------ text
// Agents are asked to answer in plain spoken sentences, but code and lists do turn up. Everything is
// added as text, never as HTML, so nothing an agent writes can run here.
const INLINE = /(`+)(.+?)\1|\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,!?;:'"])/g;

function inline(node, text) {
  let end = 0;
  for (const m of text.matchAll(INLINE)) {
    node.append(text.slice(end, m.index));
    end = m.index + m[0].length;
    if (m[2]) node.append(el("code", { textContent: m[2] }));
    else if (m[3]) node.append(el("strong", { textContent: m[3] }));
    else node.append(el("a", { href: m[5] ?? m[6], textContent: m[4] ?? m[6], target: "_blank", rel: "noreferrer" }));
  }
  node.append(text.slice(end));
  return node;
}

export function prose(text) {
  const out = document.createDocumentFragment();
  text.split(/^\s*```.*$/m).forEach((part, i) => {
    if (i % 2) {
      out.append(el("pre", { tabIndex: 0 }, el("code", { textContent: part.replace(/^\n|\s+$/g, "") })));
      return;
    }
    for (const block of part.split(/\n\s*\n/)) {
      let list = null;
      let lines = [];
      const flush = () => {
        if (lines.length) out.append(inline(el("p"), lines.join("\n")));
        lines = [];
      };
      for (const line of block.split("\n")) {
        const item = line.match(/^\s*(?:([-*+])|(\d+)[.)])\s+(.*)/);
        const title = line.match(/^#{1,6}\s+(.*)/);
        if (item) {
          flush();
          const kind = item[1] ? "UL" : "OL";
          if (list?.tagName !== kind) out.append((list = el(kind)));
          if (kind === "OL" && !list.childElementCount) list.start = Number(item[2]);
          list.append(inline(el("li"), item[3]));
          continue;
        }
        list = null;
        if (title) {
          flush();
          out.append(el("p", {}, inline(el("strong"), title[1])));
        } else if (line.trim()) lines.push(line);
      }
      flush();
    }
  });
  return out;
}

// ------------------------------------------------------------------ steps
/** What an agent does while it works, one line per tool call. Long lists fold to the last few. */
class Steps {
  constructor(color) {
    this.list = el("ol");
    this.more = el("button", { type: "button", className: "more", hidden: true });
    this.more.onclick = () => {
      this.node.classList.toggle("open");
      this.fold();
    };
    this.node = el("div", { className: "steps" }, this.more, this.list);
    this.node.style.setProperty("--agent", color);
    this.current = null;
  }

  add(text) {
    this.settle("check");
    this.current = { text, since: now(), time: el("time"), words: el("span", { textContent: text }) };
    this.current.node = el("li", { className: "now" }, el("i", { className: "spin" }), this.current.words, this.current.time);
    this.list.append(this.current.node);
    this.fold();
  }

  settle(mark, note = "") {
    const step = this.current;
    if (!step) return;
    step.node.className = mark;
    step.node.firstChild.replaceWith(icon(mark));
    step.words.textContent = mark === "check" ? asDone(step.text) : `${step.text} (${note})`;
    step.time.remove();
    this.current = null;
  }

  tick(t) {
    const s = this.current ? Math.floor(t - this.current.since) : 0;
    if (s > 1) this.current.time.textContent = `${s}s`;
  }

  fold() {
    const open = this.node.classList.contains("open");
    const hidden = this.list.children.length - STEPS_SHOWN;
    [...this.list.children].forEach((li, i) => (li.hidden = !open && i < hidden));
    this.more.hidden = hidden <= 0;
    this.more.textContent = open ? "Show fewer steps" : `${hidden} earlier step${hidden === 1 ? "" : "s"}`;
  }
}

// ------------------------------------------------------------------ conversation
export class Chat {
  constructor(log, jump, agent, suggest) {
    this.log = log;
    this.jump = jump;
    this.agent = agent; // name -> what is known about the agent
    this.suggest = suggest;
    this.follows = true;
    log.addEventListener("scroll", () => {
      this.follows = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      jump.hidden = this.follows;
    });
    jump.onclick = () => this.follow();
    new ResizeObserver(() => this.follows && this.follow()).observe(log);
    this.clear();
  }

  clear() {
    this.steps = new Map(); // agent -> what it is doing
    this.reply = null;
    this.waiting = [];
    this.last = "";
    this.lastError = "";
    this.log.replaceChildren();
    this.follows = true;
    this.jump.hidden = true;
    this.welcome = null;
  }

  /** What an empty conversation shows. */
  hello(info) {
    if (this.log.childElementCount > (this.welcome ? 1 : 0)) return;
    const text = info.available
      ? "Ask anything, out loud or down here."
      : `${info.label} isn't installed yet.${info.install ? " This installs it:" : ""}`;
    const box = el("div", { className: "welcome" }, el("p", { textContent: text }));
    if (info.available)
      for (const idea of ["What changed in this repo today?", "Run the tests and tell me what fails.", "Walk me through how this project fits together."])
        box.append(el("button", { type: "button", textContent: idea, onclick: () => this.suggest(idea) }));
    else if (info.install) box.append(el("code", { textContent: info.install }));
    this.log.replaceChildren((this.welcome = box));
  }

  add(node, before = null) {
    this.welcome?.remove();
    this.welcome = null;
    this.log.insertBefore(node, before);
    while (this.log.childElementCount > LIMIT) this.log.firstElementChild.remove();
    this.keepUp();
    return node;
  }

  keepUp() {
    if (this.follows) this.follow();
  }

  follow() {
    this.follows = true;
    this.jump.hidden = true;
    this.log.scrollTop = this.log.scrollHeight;
  }

  apply(ev) {
    const t = ev.type;
    if (t === "team_message") this.team(ev);
    else if (t === "transcript") ev.role === "user" ? this.said(ev) : this.answered(ev);
    else if (t === "activity") ev.team || this.step(ev);
    else if (t === "wake") this.note(`${ev.label} is on the line`);
    else if (t === "sleep") {
      this.abandon("stopped");
      this.sent(null, "not sent");
      this.note("Call ended");
    } else if (t === "error") this.failed(ev);
    else if (t === "cancelled") this.abandon("stopped");
    else if (t === "approval_result" && !ev.auto)
      this.note({ allow: "You allowed it", always: "Allowed for the rest of this call", deny: "You said no", timeout: "No answer, so it was skipped" }[ev.decision] ?? ev.decision);
    else if (ev.replay) return; // the rest only matters while it happens
    else if (t === "partial") this.write(ev);
    else if (t === "dequeued") this.sent(ev.agent, ev.dropped ? "not sent" : "");
    else if (t === "log" && !/^(HeyAgent ready|Downloading|Loading|Web page)/.test(ev.message ?? "")) this.note(ev.message);
  }

  said(ev) {
    const info = this.agent(ev.agent);
    const note = el("span", { textContent: ev.queued && !ev.replay ? "waits until it's done" : "" });
    const to = this.last && this.last !== ev.agent ? `to ${info.label} ` : "";
    this.last = ev.agent;
    const node = el("article", { className: "you" }, el("p", { textContent: ev.text }), el("footer", {}, note, ` ${to}${clock(ev.ts)}`));
    node.style.setProperty("--agent", info.color);
    this.add(node);
    if (note.textContent) this.waiting.push({ agent: ev.agent, note });
  }

  /** What waited for an agent is on its way or, with a note, never will be. */
  sent(agent, note = "") {
    this.waiting = this.waiting.filter((w) => {
      if (agent && w.agent !== agent) return true;
      w.note.textContent = note;
      return false;
    });
  }

  step(ev) {
    let steps = this.steps.get(ev.agent);
    if (!steps) {
      steps = new Steps(this.agent(ev.agent).color);
      this.steps.set(ev.agent, steps);
      this.add(steps.node, this.reply?.node ?? null);
    }
    steps.add(String(ev.text ?? ""));
    this.keepUp();
  }

  message(ev) {
    const info = this.agent(ev.agent);
    this.last = ev.agent;
    const reply = { text: "", body: el("div", { className: "prose" }), time: el("span") };
    reply.node = el("article", { className: "agent" }, el("header", {}, chip(info), el("b", { textContent: info.label }), reply.time), reply.body);
    reply.node.style.setProperty("--agent", info.color);
    this.add(reply.node);
    return reply;
  }

  /** A piece of an answer that is still being written. */
  write(ev) {
    let text = String(ev.text ?? "");
    if (!this.reply) {
      this.reply = this.message(ev);
      this.reply.node.classList.add("live");
      text = text.trimStart();
    } else if (/[.!?]$/.test(this.reply.text) && /^\p{Lu}/u.test(text)) text = " " + text; // whole messages come without a space
    this.reply.text += text;
    this.reply.body.textContent = this.reply.text;
    this.keepUp();
  }

  answered(ev) {
    this.finish("check", "", ev.agent);
    const text = String(ev.text || this.reply?.text || "");
    if (!text) return;
    const reply = this.reply ?? this.message(ev);
    this.reply = null;
    reply.node.classList.remove("live");
    reply.body.replaceChildren(prose(text));
    reply.time.textContent = clock(ev.ts) + (ev.seconds != null ? `, took ${lasted(ev.seconds)}` : "");
    this.keepUp();
  }

  /** What one agent asked another, or its answer. */
  team(ev) {
    this.finish("check", "", ev.agent);
    const [from, to] = [this.agent(ev.agent), this.agent(ev.to)];
    const ask = ev.kind === "ask";
    const did = ask ? "asked" : ev.failed ? "couldn't help" : "answered";
    const body = el("div", { className: "prose" }, prose(String(ev.text ?? "")));
    const node = el("article", { className: "agent team" },
      el("header", {}, el("i", { className: "pair" }, chip(from), chip(to)),
        el("span", {}, el("b", { textContent: from.label }), ` ${did} `, el("b", { textContent: to.label })),
        el("span", { textContent: ev.seconds != null ? `took ${lasted(ev.seconds)}` : clock(ev.ts) })), body);
    node.style.setProperty("--agent", from.color);
    this.add(node);
    if (body.scrollHeight > 190) {
      // Agents write each other long letters. The start is enough to follow along.
      const more = el("button", { type: "button", className: "more", textContent: "Show all" });
      node.classList.add("folded");
      more.onclick = () => (more.textContent = node.classList.toggle("folded") ? "Show all" : "Show less");
      node.append(more);
      this.keepUp();
    }
  }

  finish(mark, note = "", agent = null) {
    for (const [name, steps] of this.steps) {
      if (agent && name !== agent) continue;
      steps.settle(mark, note);
      this.steps.delete(name);
    }
  }

  /** The turn ended without a finished answer. */
  abandon(why) {
    this.finish("cross", why);
    if (!this.reply) return;
    this.reply.node.classList.remove("live");
    this.reply.time.textContent = why;
    this.reply = null;
  }

  note(text) {
    this.add(el("p", { className: "note", textContent: text }));
  }

  failed(ev) {
    const text = String(ev.message ?? "Something went wrong.");
    this.abandon("failed");
    if (text === this.lastError && this.log.lastElementChild?.className === "error") return;
    this.lastError = text;
    this.add(el("div", { className: "error" }, icon("alert"), el("p", { textContent: text })));
  }

  tick(t) {
    for (const steps of this.steps.values()) steps.tick(t);
  }
}
