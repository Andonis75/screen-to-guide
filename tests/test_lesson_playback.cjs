/* Run with: node --test tests/test_lesson_playback.cjs
 * Executes the actual HTML template, including its generated chapter/image
 * buttons. The media element and clock are deterministic; no browser package,
 * network request, or video fixture is required.
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { Blob, atob, resolveObjectURL } = require("node:buffer");

const template = fs.readFileSync(path.join(__dirname, "../assets/lesson.html"), "utf8");
const applicationScript = html => [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)]
  .map(match => match[1]).find(source => source.includes('"use strict"'));
assert.ok(applicationScript(template), "lesson.html must contain its application script");
const compiledScripts = new Map();
const activePlayers = new Set();
const descendants = element => element.children.flatMap(child =>
  typeof child === "object" ? [child, ...descendants(child)] : []);

test.afterEach(() => {
  // Node owns its Blob registry beyond a VM context. Revoke test-owned URLs
  // after each simulated document, like releasing a real document's lifetime.
  for (const player of activePlayers) player.dispose();
  activePlayers.clear();
});

class Element {
  constructor(tagName = "div") {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.listeners = new Map();
    this.attributes = new Map();
    this.textContent = "";
    this.className = "";
    this.hidden = false;
    this.open = false;
    this.parentNode = null;
    this.style = {};
  }
  append(...children) {
    for (const child of children) {
      if (typeof child === "object") child.parentNode = this;
      this.children.push(child);
    }
  }
  appendChild(child) { this.append(child); return child; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? (name === "src" ? this.src || null : null); }
  addEventListener(name, callback) {
    if (!this.listeners.has(name)) this.listeners.set(name, new Set());
    this.listeners.get(name).add(callback);
  }
  removeEventListener(name, callback) { this.listeners.get(name)?.delete(callback); }
  emit(name, properties = {}) {
    const event = { type: name, target: this, ...properties };
    for (const callback of [...(this.listeners.get(name) || [])]) callback(event);
  }
  click() { this.emit("click"); }
  showModal() { this.open = true; }
  close() { this.open = false; this.emit("close"); }
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(child => child !== this);
    this.parentNode = null;
  }
  focus() {}
  select() {}
  decode() { return Promise.resolve(); }
  getBoundingClientRect() { return { left: 0, top: 0, right: 100, bottom: 100 }; }
}

class Clock {
  constructor() { this.nextId = 1; this.pending = new Map(); this.now = 0; }
  schedule(callback, kind, delay = 0) {
    const id = this.nextId++;
    this.pending.set(id, { id, callback, kind, delay });
    return id;
  }
  cancel(id) { this.pending.delete(id); }
  snapshot() { return [...this.pending.values()]; }
  invoke(job, video) {
    job.callback(this.now, { mediaTime: video.currentTime, presentedFrames: 1 });
  }
  tick(video, milliseconds = 20) {
    this.now += milliseconds;
    // Only run the current generation; monitors may enqueue their next tick.
    for (const job of this.snapshot()) {
      if (!this.pending.has(job.id)) continue;
      if (job.kind !== "interval") this.pending.delete(job.id);
      this.invoke(job, video);
    }
  }
}

class Video extends Element {
  constructor(clock) {
    super("video");
    this.clock = clock;
    this.currentTime = 0;
    this.duration = 910;
    this.readyState = 4;
    this.paused = true;
    this.ended = false;
    this.playbackRate = 1;
    this.seeking = false;
    this.playCount = 0;
  }
  load() { this.loadCount = (this.loadCount || 0) + 1; }
  play() {
    this.playCount++;
    if (this.paused) {
      this.paused = false;
      this.ended = false;
      this.emit("play");
      this.emit("playing");
    }
    return Promise.resolve();
  }
  pause() {
    if (!this.paused) { this.paused = true; this.emit("pause"); }
  }
  seek(seconds) {
    this.seeking = true;
    this.currentTime = seconds;
    this.emit("seeking");
    this.seeking = false;
    this.emit("seeked");
  }
  beginAsyncSeek(seconds) {
    this.seeking = true;
    this.currentTime = seconds;
    this.emit("seeking");
  }
  completeAsyncSeek(actualSeconds = this.currentTime) {
    // Browsers report seek completion separately from assigning currentTime.
    // Allow a small differing final media time; this is a clock simulation,
    // not proof of codec/keyframe precision in any browser.
    this.currentTime = actualSeconds;
    this.seeking = false;
    this.emit("seeked");
  }
  requestVideoFrameCallback(callback) { return this.clock.schedule(callback, "video-frame"); }
  cancelVideoFrameCallback(id) { this.clock.cancel(id); }
}

function createPlayer({ readyState = 4, payload, payloadText, html = template } = {}) {
  const clock = new Clock(), video = new Video(clock), elements = new Map();
  const createdElements = new Set(), objectUrls = new Set();
  video.readyState = readyState;
  for (const match of html.matchAll(/\bid="([^"]+)"/g)) elements.set(match[1], new Element());
  elements.set("video", video);
  const chapter = (title, start, end, screenshot) => ({
    title, start_seconds: start, end_seconds: end, paragraphs: [], bullets: [],
    steps: [], code_blocks: [], note: "", images: screenshot === undefined ? [] : [{
      timestamp_seconds: screenshot, path: "frames/example.jpg", caption: "配置界面",
    }],
  });
  const data = payload || {
    markdown: "Test lesson",
    lesson: {
      title: "MCP 教学", summary: "测试章节播放范围", video: "source.mkv",
      source: { name: "source.mkv", duration_seconds: 910, width: 1920, height: 1080 },
      prerequisites: [], glossary: [], references: [],
      sections: [chapter("在 Cline 中配置 MCP", 223, 330, 240), chapter("下一章", 400, 480)],
    },
  };
  video.duration = data.lesson.source.duration_seconds;
  elements.get("lesson-data").textContent = payloadText || JSON.stringify(data);
  for (const element of elements.values()) createdElements.add(element);
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, new Element());
      return elements.get(id);
    },
    createElement(name) {
      const element = new Element(name);
      createdElements.add(element);
      return element;
    },
    body: new Element("body"),
    get images() { return [...createdElements].filter(element => element.tagName === "IMG"); },
    querySelectorAll(selector) {
      if (selector === "#toc a") return descendants(elements.get("toc")).filter(element => element.tagName === "A");
      if (selector === "#overview,.chapter,.auxiliary:not([hidden])") {
        return [...createdElements].filter(element => element === elements.get("overview") ||
          element.className.split(/\s+/).includes("chapter") ||
          (element.className.split(/\s+/).includes("auxiliary") && !element.hidden));
      }
      throw new Error(`Unhandled test DOM selector: ${selector}`);
    },
  };
  class DocumentURL extends URL {
    static createObjectURL(blob) {
      const url = URL.createObjectURL(blob);
      objectUrls.add(url);
      return url;
    }
    static revokeObjectURL(url) { URL.revokeObjectURL(url); objectUrls.delete(url); }
  }
  class IntersectionObserver {
    constructor(callback) { this.callback = callback; this.observed = new Set(); }
    observe(element) { this.observed.add(element); }
    disconnect() { this.observed.clear(); }
  }
  const globals = {
    console, document, performance: { now: () => clock.now },
    setTimeout: (fn, delay) => clock.schedule(fn, "timeout", delay),
    clearTimeout: id => clock.cancel(id),
    setInterval: (fn, delay) => clock.schedule(fn, "interval", delay),
    clearInterval: id => clock.cancel(id),
    requestAnimationFrame: fn => clock.schedule(fn, "animation-frame"),
    cancelAnimationFrame: id => clock.cancel(id),
    URL: DocumentURL, Blob, atob, IntersectionObserver,
    print() {},
  };
  globals.window = globals;
  const context = vm.createContext(globals);
  if (!compiledScripts.has(html)) compiledScripts.set(html, new vm.Script(applicationScript(html), { filename: "lesson.html" }));
  try {
    compiledScripts.get(html).runInContext(context);
  } catch (error) {
    for (const url of objectUrls) URL.revokeObjectURL(url);
    throw error;
  }
  const chapterButtons = descendants(elements.get("chapters"))
    .filter(element => element.className === "jump");
  const imageButtons = descendants(elements.get("chapters"))
    .filter(element => element.className === "figure-time");
  const player = {
    clock, video, elements, chapterButtons, imageButtons, document, objectUrls,
    dispose() {
      if (elements.get("player").open) elements.get("player").close();
      for (const url of objectUrls) URL.revokeObjectURL(url);
      objectUrls.clear();
    },
    open(start, end, title = "测试章节") {
      context.testArgs = [start, end, title];
      vm.runInContext("openVideo(...testArgs)", context);
    },
    reach(seconds) { video.currentTime = seconds; video.emit("timeupdate"); },
  };
  activePlayers.add(player);
  return player;
}

test("generated chapter button starts its chapter and clamps playback to the exact end", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  assert.equal(p.video.currentTime, 223);
  assert.equal(p.video.paused, false);
  assert.equal(p.elements.get("player").open, true);
  assert.equal(p.elements.get("player-title").textContent, "在 Cline 中配置 MCP");
  p.reach(330.27);
  assert.equal(p.video.paused, true, "chapter playback must stop at the endpoint");
  assert.equal(p.video.currentTime, 330, "timeupdate overshoot must be corrected");
});

test("replaying a completed chapter restarts its selected range and remains bounded", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.reach(330);
  p.video.play();
  assert.equal(p.video.currentTime, 223);
  assert.equal(p.video.paused, false);
  p.reach(331);
  assert.equal(p.video.paused, true);
  assert.equal(p.video.currentTime, 330);
});

test("pausing and resuming inside a chapter preserves the current position", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.reach(260);
  p.video.pause();
  p.video.play();
  assert.equal(p.video.currentTime, 260);
  assert.equal(p.video.paused, false);
});

test("screenshot playback retains its whole chapter range and the replay button restarts the chapter", () => {
  const p = createPlayer();
  p.imageButtons[0].click();
  assert.equal(p.video.currentTime, 240);
  p.video.seek(230);
  assert.equal(p.video.currentTime, 230, "screenshot playback may seek back within its chapter");
  p.video.seek(100);
  assert.equal(p.video.currentTime, 223);
  p.reach(330.15);
  assert.equal(p.video.paused, true, "screenshot playback must retain its chapter end");
  assert.equal(p.video.currentTime, 330);
  p.elements.get("replay-chapter").click();
  assert.equal(p.video.currentTime, 223);
  assert.equal(p.video.paused, false);
  p.reach(330.2);
  assert.equal(p.video.paused, true);
  assert.equal(p.video.currentTime, 330);
});

test("seeking stays inside the selected range and reaching the end pauses", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.seek(100);
  assert.equal(p.video.currentTime, 223);
  p.video.seek(280);
  assert.equal(p.video.currentTime, 280);
  p.video.seek(500);
  assert.equal(p.video.currentTime, 330);
  assert.equal(p.video.paused, true);
});

test("full-video control explicitly removes the previous chapter boundary", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.reach(330);
  p.elements.get("watch-all").click();
  assert.equal(p.video.currentTime, 0);
  p.reach(500);
  p.clock.tick(p.video);
  assert.equal(p.video.paused, false);
  assert.equal(p.video.currentTime, 500);
  p.video.seek(100);
  assert.equal(p.video.currentTime, 100);
});

test("the in-player full-video button permits continuing beyond the chapter end", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.reach(330);
  p.elements.get("continue-video").click();
  assert.equal(p.video.paused, false);
  p.reach(500);
  p.clock.tick(p.video);
  assert.equal(p.video.paused, false);
  assert.equal(p.video.currentTime, 500);
  p.video.seek(100);
  assert.equal(p.video.currentTime, 100);
});

test("active boundary monitor stops playback even before the next timeupdate event", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  assert.ok(p.clock.pending.size > 0, "bounded playback needs an active boundary monitor");
  p.video.currentTime = 330.04;
  p.clock.tick(p.video);
  assert.equal(p.video.paused, true);
  assert.equal(p.video.currentTime, 330);
});

test("switching chapters cancels old callbacks without stopping the new chapter", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  const previousCallbacks = p.clock.snapshot();
  assert.ok(previousCallbacks.length > 0, "this regression must exercise a queued callback");
  p.chapterButtons[1].click();
  p.video.currentTime = 410;
  for (const callback of previousCallbacks) p.clock.invoke(callback, p.video);
  p.video.emit("timeupdate");
  assert.equal(p.video.paused, false);
  assert.equal(p.video.currentTime, 410);
  p.reach(480.1);
  assert.equal(p.video.paused, true);
  assert.equal(p.video.currentTime, 480);
});

test("closing the player stops it, cancels monitoring, and makes queued callbacks harmless", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  const previousCallbacks = p.clock.snapshot();
  assert.ok(previousCallbacks.length > 0, "this regression must exercise a queued callback");
  p.elements.get("close-video").click();
  assert.equal(p.elements.get("player").open, false);
  assert.equal(p.video.paused, true);
  assert.equal(p.clock.pending.size, 0, "closing must release the playback monitor");
  p.video.currentTime = 340;
  for (const callback of previousCallbacks) p.clock.invoke(callback, p.video);
  p.video.emit("timeupdate");
  assert.equal(p.video.currentTime, 340);
  assert.equal(p.video.paused, true);
  assert.equal(p.clock.pending.size, 0);
});

test("only the latest chapter request starts when media metadata arrives", () => {
  const p = createPlayer({ readyState: 0 });
  p.chapterButtons[0].click();
  p.chapterButtons[1].click();
  assert.equal(p.video.paused, true);
  p.video.readyState = 1;
  p.video.emit("loadedmetadata");
  assert.equal(p.video.currentTime, 400);
  assert.equal(p.video.paused, false);
  p.reach(480.1);
  assert.equal(p.video.currentTime, 480);
  assert.equal(p.video.paused, true);
});

test("the last chapter uses the actual media end when the documented end is rounded up", () => {
  const p = createPlayer();
  p.open(900, 910.1, "最后一章");
  p.video.currentTime = p.video.duration;
  p.video.paused = true;
  p.video.ended = true;
  p.video.emit("ended");
  assert.equal(p.video.currentTime, 910);
  assert.equal(p.video.paused, true);
  assert.equal(p.clock.pending.size, 0);
  p.video.play();
  assert.equal(p.video.currentTime, 900);
  p.reach(910);
  assert.equal(p.video.paused, true);
});

test("changing playback speed keeps the chapter monitor active and bounded", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.currentTime = 329.9;
  p.video.playbackRate = 2;
  p.video.emit("ratechange");
  assert.ok(p.clock.pending.size > 0);
  p.video.currentTime = 330.03;
  p.clock.tick(p.video);
  assert.equal(p.video.paused, true);
  assert.equal(p.video.currentTime, 330);
});

test("metadata arriving after the dialog closes does not restart playback", () => {
  const p = createPlayer({ readyState: 0 });
  p.chapterButtons[0].click();
  p.elements.get("close-video").click();
  p.video.readyState = 1;
  p.video.emit("loadedmetadata");
  assert.equal(p.video.playCount, 0);
  assert.equal(p.video.paused, true);
  assert.equal(p.elements.get("player").open, false);
  assert.equal(p.clock.pending.size, 0);
});

test("simulated asynchronous seek completion preserves a slightly rounded in-range position", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.beginAsyncSeek(260.2);
  p.video.completeAsyncSeek(260.216);
  assert.equal(p.video.currentTime, 260.216);
  assert.equal(p.video.paused, false);
  p.reach(330.03);
  assert.equal(p.video.currentTime, 330);
  assert.equal(p.video.paused, true);
});

test("simulated late seek completion beyond the chapter end remains paused and is corrected", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.beginAsyncSeek(350);
  assert.equal(p.video.paused, true);
  p.video.completeAsyncSeek(330.035);
  assert.equal(p.video.currentTime, 330);
  assert.equal(p.video.paused, true);
  assert.equal(p.clock.pending.size, 0);
});

test("simulated old seek completion after a chapter switch respects the newly selected range", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.beginAsyncSeek(260);
  p.chapterButtons[1].click();
  p.video.completeAsyncSeek(260.02);
  assert.equal(p.video.currentTime, 400);
  assert.equal(p.video.paused, false);
  p.reach(480.04);
  assert.equal(p.video.currentTime, 480);
  assert.equal(p.video.paused, true);
});

test("simulated seek completion after closing cannot restart playback or its monitor", () => {
  const p = createPlayer();
  p.chapterButtons[0].click();
  p.video.beginAsyncSeek(260);
  const playCount = p.video.playCount;
  p.elements.get("close-video").click();
  p.video.completeAsyncSeek(340);
  assert.equal(p.video.playCount, playCount);
  assert.equal(p.video.paused, true);
  assert.equal(p.elements.get("player").open, false);
  assert.equal(p.clock.pending.size, 0);
});

// Optional acceptance fixture: execute the generated HTML's own application
// script and embedded chapter data with deterministic media/clock events.
// This validates playback behavior; it does not claim browser codec/UI testing.
if (process.env.SCREEN_GUIDE_PLAYBACK_HTML) {
  const html = fs.readFileSync(process.env.SCREEN_GUIDE_PLAYBACK_HTML, "utf8");
  const embedded = html.match(/<script\b[^>]*\bid="lesson-data"[^>]*>([\s\S]*?)<\/script>/);
  assert.ok(embedded, "generated guide must embed its lesson payload");
  const payload = JSON.parse(embedded[1]);
  for (const [index, section] of payload.lesson.sections.entries()) {
    test(`generated guide chapter ${index + 1}: start, endpoint, replay, and full-video continuation`, () => {
      const p = createPlayer({ html, payload, payloadText: embedded[1] });
      const start = section.start_seconds;
      const end = Math.min(section.end_seconds, p.video.duration);
      assert.ok(end > start, "chapter must have a playable interval");
      p.chapterButtons[index].click();
      assert.equal(p.video.currentTime, start);
      assert.equal(p.video.paused, false);
      p.reach(end - 0.2);
      p.clock.tick(p.video);
      assert.equal(p.video.paused, false, "must not stop early");
      p.video.currentTime = end + 0.1;
      p.clock.tick(p.video);
      assert.equal(p.video.currentTime, end);
      assert.equal(p.video.paused, true);
      p.elements.get("replay-chapter").click();
      assert.equal(p.video.currentTime, start);
      assert.equal(p.video.paused, false);
      p.reach(end + 0.1);
      assert.equal(p.video.currentTime, end);
      assert.equal(p.video.paused, true);
      if (end < p.video.duration) {
        p.elements.get("continue-video").click();
        p.reach(Math.min(end + 1, p.video.duration - 0.01));
        p.clock.tick(p.video);
        assert.equal(p.video.paused, false);
        assert.ok(p.video.currentTime > end);
      }
    });
  }
  test("generated guide screenshot links stop at their owning chapter boundary", () => {
    const p = createPlayer({ html, payload, payloadText: embedded[1] });
    const screenshots = payload.lesson.sections.flatMap(section =>
      (section.images || []).map(image => ({ section, image })));
    assert.equal(p.imageButtons.length, screenshots.length);
    screenshots.forEach(({ section, image }, index) => {
      p.imageButtons[index].click();
      assert.equal(p.video.currentTime, image.timestamp_seconds);
      p.reach(section.end_seconds + 0.1);
      assert.equal(p.video.currentTime, Math.min(section.end_seconds, p.video.duration));
      assert.equal(p.video.paused, true);
      p.elements.get("replay-chapter").click();
      assert.equal(p.video.currentTime, section.start_seconds);
    });
  });

  if (payload.embedded_resources) {
    test("standalone initializes every image, original/evidence link and video with real byte-identical Blob URLs", async () => {
      assert.ok(process.env.SCREEN_GUIDE_PLAYBACK_SOURCE_DIR,
        "Set SCREEN_GUIDE_PLAYBACK_SOURCE_DIR to the original guide directory for standalone byte comparisons");
      const sourceRoot = path.resolve(process.env.SCREEN_GUIDE_PLAYBACK_SOURCE_DIR);
      const p = createPlayer({ html, payload, payloadText: embedded[1] });
      const nodes = descendants(p.elements.get("chapters"));
      const expectedImages = payload.lesson.sections.flatMap(section => section.images);
      const originalLinks = nodes.filter(element => element.tagName === "FIGURE")
        .map(figure => figure.children.find(element => element.tagName === "A"));
      const evidenceLinks = nodes.filter(element => element.className === "command-sources")
        .flatMap(descendants).filter(element => element.tagName === "A");
      const expectedEvidence = payload.lesson.sections.flatMap(section => section.steps.flatMap((_, step) =>
        (section.commands || []).filter(command => command.step_number === step + 1))
        .flatMap(command => command.evidence));
      assert.equal(p.document.images.length, expectedImages.length, "all chapter images must initialize");
      assert.equal(originalLinks.length, expectedImages.length, "all original-image links must initialize");
      assert.equal(evidenceLinks.length, expectedEvidence.length, "all command-evidence links must initialize");
      const verified = new Map();
      const verifyBlob = async (url, relative, type) => {
        assert.ok(typeof url === "string" && url.startsWith("blob:"), `${relative} must use a Blob URL`);
        const blob = resolveObjectURL(url);
        assert.ok(blob instanceof Blob, `${relative} must resolve in the native Node Blob registry`);
        assert.ok(blob.type.startsWith(type), `${relative} must have the expected media type`);
        assert.ok(!path.isAbsolute(relative) && !relative.includes("\\") && !relative.split("/").includes(".."));
        const target = path.resolve(sourceRoot, relative);
        const within = path.relative(sourceRoot, target);
        assert.ok(within && !within.startsWith("..") && !path.isAbsolute(within), "source media must stay inside the source directory");
        if (verified.has(relative)) {
          assert.equal(url, verified.get(relative), "repeated references must reuse the same valid Blob URL");
          return;
        }
        const actual = Buffer.from(await blob.arrayBuffer()), original = fs.readFileSync(target);
        assert.equal(actual.length, original.length, `${relative} byte length differs`);
        assert.equal(Buffer.compare(actual, original), 0, `${relative} bytes differ from the source file`);
        verified.set(relative, url);
      };
      for (let index = 0; index < expectedImages.length; index++) {
        await verifyBlob(p.document.images[index].src, expectedImages[index].path, "image/");
        await verifyBlob(originalLinks[index].href, expectedImages[index].path, "image/");
      }
      for (let index = 0; index < expectedEvidence.length; index++) {
        await verifyBlob(evidenceLinks[index].href, expectedEvidence[index].image, "image/");
      }
      assert.ok(!p.video.src, "standalone video should be decoded lazily when playback is requested");
      p.chapterButtons[0].click();
      await verifyBlob(p.video.src, payload.lesson.video, "video/mp4");
      const videoUrl = p.video.src;
      p.elements.get("close-video").click();
      assert.ok(resolveObjectURL(videoUrl), "closing the dialog must retain media for subsequent replay");
      p.chapterButtons[0].click();
      assert.equal(p.video.src, videoUrl, "reopening must reuse the existing video Blob");
      assert.equal(p.objectUrls.size, verified.size, "initialization/replay must not allocate duplicate resource URLs");
    });
  }
}
