// The big soap bubble, drawn on the graphics card. Its film swirls while an agent works, its skin
// trembles with the voice, sound runs through the air around it, and it pops when a call ends.

const WAVES = 24; // loudness readings that travel through the air around the bubble
const WAVE_S = 0.05;
const MAX_PIXELS = 1100;

const VERTEX = `#version 300 es
in vec2 at; void main() { gl_Position = vec4(at, 0., 1.); }`;

const FRAGMENT = `#version 300 es
precision highp float;
uniform vec2 size;
uniform float t, level, awake, busy, stir, scale, pop, way, solid;
uniform vec3 tint;
uniform vec2 look;
uniform float wave[${WAVES}];
out vec4 color;

float hash(vec3 p) { p = fract(p * .3183099 + .1); p *= 17.; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float noise(vec3 x) {
  vec3 i = floor(x), f = fract(x); f = f * f * (3. - 2. * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1, 0, 0)), f.x), mix(hash(i + vec3(0, 1, 0)), hash(i + vec3(1, 1, 0)), f.x), f.y),
             mix(mix(hash(i + vec3(0, 0, 1)), hash(i + vec3(1, 0, 1)), f.x), mix(hash(i + vec3(0, 1, 1)), hash(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}
float fbm(vec3 p) { float a = .5, s = 0.; for (int i = 0; i < 4; i++) { s += a * noise(p); p = p * 2.03 + 11.7; a *= .5; } return s; }
float band(float x, float a, float b, float soft) { return smoothstep(a - soft, a + soft, x) * (1. - smoothstep(b - soft, b + soft, x)); }
float turn(float a, float b) { return abs(mod(a - b + 3.14159, 6.28318) - 3.14159); }

void main() {
  vec2 p = (gl_FragCoord.xy - .5 * size) / (.25 * size.y); // the picture is 4 wide, a full bubble has radius 1
  float pixel = 4. / size.y;
  float r = length(p), a = atan(p.y, p.x);
  float tremble = (.009 * sin(2. * a + t * 1.1) + .006 * sin(3. * a - t * 1.7 + 1.) + .004 * sin(5. * a + t * 2.6)) * (1. + 2.2 * level);
  float R = scale * (1. + tremble + .05 * level + .12 * pop);
  float d = r - R;
  float inside = smoothstep(pixel, -pixel, d);
  vec3 light = vec3(0.);
  float cover = 0.;

  if (inside < 1.) { // the air
    d = max(d, 0.);
    float x = d / .95;
    if (x < 1.) {
      float at = (way > 0. ? x : 1. - x) * ${WAVES - 1}.;
      int k = int(at);
      float loud = mix(wave[k], wave[min(k + 1, ${WAVES - 1})], fract(at));
      float ring = pow(.5 + .5 * cos(d * 30. - way * t * 24.), 5.);
      light += vec3(1.) * loud * ring * (1. - x) * (1. - x) * .55;
      light += mix(tint, vec3(1.), .35) * exp(-d * 5.5) * (.10 + .45 * level) * awake * (1. - x);
    }
    light *= 1. - inside;
  }

  if (inside > 0.) {
    vec2 q = p / R;
    float z = sqrt(max(0., 1. - dot(q, q)));
    float edge = 1. - z, len = length(q);
    float s = sin(t * .13), c = cos(t * .13);
    vec3 n = vec3(c * q.x + s * z, q.y, c * z - s * q.x);
    // The film: thin on top, thick below, always draining and swirling. Its thickness makes the colors.
    float f = fbm(n * 1.25 + vec3(0., -stir * .7, stir * .5));
    f = fbm(n * 1.1 + f * 1.9 + vec3(stir * .35, stir * .2, 0.));
    float path = (.62 + 1.25 * f - .34 * q.y) / max(.42, sqrt(1. - .62 * len * len));
    vec3 film = .5 + .5 * cos(6.28318 * (path * vec3(1., 1.14, 1.32) * 1.25 + vec3(.02, .36, .68)));
    film = mix(film, mix(tint, vec3(1.), .30), .50 - .18 * awake);
    vec3 skin = film * (.15 + .05 * awake + .92 * pow(edge, 1.45) * (.55 + .45 * awake));
    skin += mix(tint, vec3(1.), .25) * (.16 + .55 * level) * awake * smoothstep(1.05, 0., length(q - vec2(0., -.12)));
    skin += vec3(1.) * band(len, .955, .992, .012) * (.18 + .30 * smoothstep(-.6, 1., q.y));
    // A window above, seen in the front of the bubble and, upside down, in its back.
    vec2 h = q - look * .06;
    float hr = length(h), ha = atan(h.y, h.x);
    float pane = band(hr, .70, .885, .022) * (1. - smoothstep(.34, .46, turn(ha, 2.28)));
    skin += vec3(1.) * pane * (.30 + .30 * smoothstep(.70, .88, hr));
    skin += vec3(1.) * band(hr, .80, .865, .02) * (1. - smoothstep(.05, .13, turn(ha, 1.68))) * .42;
    vec2 g = q + look * .04;
    skin += mix(tint, vec3(1.), .55) * band(length(g), .76, .90, .035) * (1. - smoothstep(.22, .50, turn(atan(g.y, g.x), -.80))) * .30;
    // A spark that runs around the rim while the agent works.
    float run = turn(a, -t * 2.6);
    skin += vec3(1.) * band(len, .90, .985, .03) * exp(-run * run * 3.5) * busy;
    skin += mix(tint, vec3(1.), .12) * (.55 - .25 * edge + .18 * q.y) * solid; // against a bright room it needs a body
    cover = .05 + .20 * pow(edge, 2.) + .66 * solid;
    // It tears open from the top.
    float hole = .62 * fbm(vec3(q * 2.6, 7.)) + .42 * (.5 - .5 * q.y);
    float left = smoothstep(pop * 1.15 - .10, pop * 1.15 + .02, hole);
    if (pop > 0.) skin *= 1. + 1.6 * band(hole, pop * 1.15 - .06, pop * 1.15 + .06, .03);
    light += skin * left * inside;
    cover *= left * inside;
  }

  if (pop > 0.) for (int i = 0; i < 18; i++) { // droplets
    float h = hash(vec3(float(i), 3., 9.));
    float w = float(i) * 2.39996;
    vec2 at = vec2(cos(w), sin(w)) * scale * (1.02 + pop * (.35 + .65 * h)) - vec2(0., .55 * pop * pop);
    float drop = (.018 + .034 * h) * (1. - pop);
    light += mix(tint, vec3(1.), .6) * smoothstep(drop + pixel, drop - pixel, length(p - at)) * (1. - pop) * .9;
  }
  color = vec4(light, clamp(cover, 0., 1.));
}`;

const ease = (from, to, rate, dt) => from + (to - from) * (1 - Math.exp(-rate * dt));

// size, how awake it looks, how fast it is stirred
const MOODS = {
  offline: [0.62, 0, 0], muted: [0.8, 0, 0], idle: [0.8, 0.35, 0], listening: [0.96, 1, 0], hearing: [0.96, 1, 0],
  transcribing: [0.96, 1, 1], thinking: [0.94, 1, 1], speaking: [1, 1, 0], approval: [0.9, 0.9, 0],
};

export class Bubble {
  constructor(canvas) {
    this.canvas = canvas;
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    this.mood = "offline";
    this.tint = this.target = [0.6, 0.6, 0.65];
    this.loud = 0; // the latest reading
    this.level = 0;
    this.wave = new Float32Array(WAVES);
    this.waveAt = 0;
    this.scale = 0;
    this.speed = 0; // of the scale, which is on a spring
    this.awake = 0;
    this.busy = 0;
    this.solid = 0;
    this.stir = 0;
    this.popAt = -9;
    this.look = [0, 0];
    this.lookAt = [0, 0];
    this.quality = 1;
    this.slow = 0;
    this.last = 0;
    this.gl = canvas.getContext("webgl2", { premultipliedAlpha: true, antialias: false, powerPreference: "low-power" });
    if (this.gl) this.gl = this.build() ? this.gl : null;
    canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
    canvas.addEventListener("webglcontextrestored", () => this.build());
    addEventListener("pointermove", (e) => {
      this.lookAt = [(e.clientX / innerWidth) * 2 - 1, 1 - (e.clientY / innerHeight) * 2];
    });
  }

  get works() {
    return !!this.gl;
  }

  build() {
    const gl = this.gl;
    const program = gl.createProgram();
    for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(kind);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) console.warn(gl.getShaderInfoLog(shader));
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const at = gl.getAttribLocation(program, "at");
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    this.at = Object.fromEntries(
      ["size", "t", "level", "awake", "busy", "stir", "scale", "pop", "way", "solid", "tint", "look", "wave"].map((n) => [n, gl.getUniformLocation(program, n)]),
    );
    return true;
  }

  show(mood, hex, loud) {
    this.mood = mood;
    this.loud = loud;
    this.target = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  }

  pop() {
    if (!this.calm.matches) this.popAt = this.last;
  }

  /** Move on to time t (seconds) and draw. Returns the bubble's size, for what floats inside it. */
  frame(t) {
    const quiet = this.mood === "idle" || this.mood === "muted" || this.mood === "offline";
    const dt = Math.min(0.1, t - this.last);
    const popping = t - this.popAt < 1.4;
    // Asleep it only breathes, which needs few pictures a second. HeyAgent runs all day.
    if (quiet && !popping && Math.abs(this.speed) < 0.01 && dt < 0.045) return this.scale;
    this.last = t;
    // Without a graphics card the processor works out every picture. When it can't keep up, draw smaller ones.
    this.slow = dt > 0.045 && !quiet ? this.slow + 1 : 0;
    if (this.slow > 10 && this.quality > 0.4) {
      this.quality *= 0.7;
      this.slow = 0;
    }
    const calm = this.calm.matches;
    const [size, awake, busy] = MOODS[this.mood] ?? MOODS.idle;
    this.awake = ease(this.awake, awake, 4, dt);
    this.busy = ease(this.busy, busy, 3, dt);
    this.solid = ease(this.solid, this.mood === "approval" ? 1 : 0, 6, dt);
    this.stir += dt * (0.2 + 1.5 * this.busy);
    this.level = ease(this.level, this.loud, this.loud > this.level ? 22 : 7, dt);
    this.tint = this.tint.map((v, i) => ease(v, this.target[i], 6, dt));
    this.look = this.look.map((v, i) => ease(v, calm ? 0 : this.lookAt[i], 5, dt));

    let pop = 0;
    if (popping) {
      const x = (t - this.popAt) / 0.55;
      if (x < 1) pop = Math.max(0.001, x);
      else if (x < 1.25) this.scale = this.speed = 0; // gone for a moment, then a new one grows
    }
    if (calm) this.scale = size;
    else if (!pop) {
      const breath = 0.012 * Math.sin(t * (quiet ? 1.1 : 1.9));
      for (let left = dt; left > 0; left -= 0.016) {
        const h = Math.min(0.016, left);
        this.speed += ((size + breath - this.scale) * 90 - this.speed * 11) * h;
        this.scale += this.speed * h;
      }
    }

    if (t - this.waveAt > WAVE_S) {
      this.waveAt = t;
      const idle = this.mood === "listening" || this.mood === "approval" ? 0.10 + 0.08 * Math.sin(t * 2) : 0;
      this.wave.copyWithin(1, 0);
      this.wave[0] = calm ? 0 : Math.max(idle, this.level);
    }
    if (this.gl && !this.gl.isContextLost()) this.draw(calm ? 3 : t, pop);
    return pop ? this.scale * (1 - pop) : this.scale;
  }

  draw(t, pop) {
    const { gl, at, canvas } = this;
    const pixels = Math.round(Math.min(MAX_PIXELS, canvas.clientWidth * Math.min(2, devicePixelRatio)) * this.quality);
    if (!pixels) return;
    if (canvas.width !== pixels) canvas.width = canvas.height = pixels;
    gl.viewport(0, 0, pixels, pixels);
    gl.uniform2f(at.size, pixels, pixels);
    gl.uniform1f(at.t, t);
    gl.uniform1f(at.level, this.level);
    gl.uniform1f(at.awake, this.awake);
    gl.uniform1f(at.busy, this.busy);
    gl.uniform1f(at.stir, this.stir);
    gl.uniform1f(at.solid, this.solid);
    gl.uniform1f(at.scale, Math.max(0.001, this.scale));
    gl.uniform1f(at.pop, pop);
    gl.uniform1f(at.way, this.mood === "hearing" || this.mood === "listening" ? -1 : 1);
    gl.uniform3fv(at.tint, this.tint);
    gl.uniform2fv(at.look, this.look);
    gl.uniform1fv(at.wave, this.wave);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
