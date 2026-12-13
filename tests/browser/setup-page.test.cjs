const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

// The voice map's Save and Reset (her voice card): a result is reported as done only when the gateway did it.
const VOICE_MAP = {
  enabled: true, voice: 'MekaHime_Amika', native_character: 'MekaHime_Amika', v1_voices: ['MekaHime_Amika'],
  v1_ids: ['neutral1', 'happy1'], v2_grouped: { casual: ['happy', 'neutral'] }, map: {},
  defaults: { casual_happy: 'happy1', casual_neutral: 'neutral1' },
};
const DONE = 'Voice map reset to the shipped default (adapter ON, MekaHime_Amika, built-in map).';

// The real Setup page through routing, as use-page.test.cjs serves the Use page: no server, no running stack.
// reset: how the gateway answers POST /api/voice_map/reset (a route.fulfill() answer, or 'abort'); save: how it
// answers POST /api/voice_map (the same). Every other API answers {}.
async function openVoiceMap(t, reset, save) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  t.after(() => context.close());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  t.after(() => assert.deepEqual(errors, [], 'no browser script errors'));
  const resets = [], saves = [];
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    if (url.hostname !== 'localhost') return route.fulfill({ body: '', contentType: 'text/css' });
    if (p === '/setup' || p.startsWith('/ui/')) {
      const f = path.join(root, p === '/setup' ? 'ui/setup.html' : p.slice(1));
      const contentType = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png',
        '.webp': 'image/webp', '.woff2': 'font/woff2' }[path.extname(f)];
      return route.fulfill({ body: await fs.readFile(f), contentType });
    }
    if (p === '/api/voice_map/reset') {
      resets.push(route.request().method());
      return reset === 'abort' ? route.abort() : route.fulfill(reset);
    }
    if (p === '/api/voice_map' && route.request().method() === 'POST') {
      saves.push(JSON.parse(route.request().postData() || 'null'));
      return save === 'abort' ? route.abort() : route.fulfill(save);
    }
    if (p === '/api/voice_map') return route.fulfill({ json: VOICE_MAP });
    return route.fulfill({ json: {} });
  });
  await page.goto('http://localhost:53999/setup');
  await page.waitForFunction(() => document.querySelector('#vmapGrid .vmap-register'));
  return { page, resets, saves };
}

async function press(page, id) {
  // the button is one of the Professional controls: pressed as the page's own click handler sees it
  await page.evaluate(button => document.getElementById(button).click(), id);
  await page.waitForFunction(() => document.querySelector('.oa-toast.show'));
  return page.evaluate(() => {
    const toast = document.querySelector('.oa-toast');
    return { text: toast.textContent, error: toast.classList.contains('err') };
  });
}

test('the voice map Reset says it is done only when the gateway did it', async t => {
  const { page, resets } = await openVoiceMap(t, { json: { ok: true, enabled: true, voice: 'MekaHime_Amika', map: {} } });
  assert.deepEqual(await press(page, 'vmapReset'), { text: DONE, error: false });
  assert.deepEqual(resets, ['POST']);
});

test('a refused voice map Reset shows the refusal in the gateway\'s words', async t => {
  const { page, resets } = await openVoiceMap(t, { status: 403, json: { detail: 'Use the OpenAmika page for this action.' } });
  assert.deepEqual(await press(page, 'vmapReset'), { text: 'Use the OpenAmika page for this action.', error: true });
  assert.deepEqual(resets, ['POST']);
});

test('a voice map Reset without an answer or a reason is not reported as done', async t => {
  for (const reset of ['abort', { status: 502, body: 'Bad Gateway', contentType: 'text/plain' }]) {
    const { page } = await openVoiceMap(t, reset);
    const shown = await press(page, 'vmapReset');
    assert.equal(shown.error, true, JSON.stringify(reset));
    assert.notEqual(shown.text, DONE);
    if (reset !== 'abort') assert.equal(shown.text, 'reset failed (502)');
  }
});

test('a refused voice map Save shows the refusal in the gateway\'s words, as the Reset does', async t => {
  const refusal = 'Use the OpenAmika page for this action.';
  const { page, saves } = await openVoiceMap(t, undefined, { status: 403, json: { detail: refusal } });
  assert.deepEqual(await press(page, 'vmapSave'), { text: refusal, error: true });
  assert.equal(saves.length, 1);
  assert.equal(saves[0].voice, 'MekaHime_Amika');
});

test('a voice map Save without an answer or a reason is not reported as done, and one that is done says so', async t => {
  const failed = await openVoiceMap(t, undefined, { status: 502, body: 'Bad Gateway', contentType: 'text/plain' });
  assert.deepEqual(await press(failed.page, 'vmapSave'), { text: 'save failed (502)', error: true });
  const unanswered = await openVoiceMap(t, undefined, 'abort');
  const shown = await press(unanswered.page, 'vmapSave');
  assert.equal(shown.error, true);
  assert.ok(!shown.text.startsWith('Voice adapter'), shown.text);
  const done = await openVoiceMap(t, undefined, { json: { ok: true } });
  assert.deepEqual(await press(done.page, 'vmapSave'),
    { text: 'Voice adapter ON — speaking through MekaHime_Amika.', error: false });
});

// The Setup page's "Text her" card, "Forget one person" and "Skip what she just said": the real ui/setup.html,
// setup.js, common.js, openamika.css and fonts, served through routing. Every API is a fixture and every POST is
// recorded; no server, bot, brain or model is reached. The limits are those messengers/core.py serves (limits()):
// fixtures/limits.json, which tests/test_messengers_settings.py compares with core.limits().
const LIMITS = require('./fixtures/limits.json');
const ID = { me: '111111111111111111', friend: '222222222222222222', muted: '333333333333333333',
  meka: '100000000000000001', sam: '200000000000000002',
  ask: '301000000000000001', comp: '302000000000000002', news: '303000000000000003', help: '304000000000000004', lounge: '305000000000000005',
  general: '401000000000000001', chat: '402000000000000002', unknown: '999000000000000009' };
const copy = (v) => JSON.parse(JSON.stringify(v));
const LISTEN = () => ({ enabled: false, continue_window_s: 180, context_messages: 8, nicknames: [],
  chime: { enabled: false, advisor: 'never', cooldown_s: 900, per_hour: 2, advisor_url: '', eagerness: 0.5, eagerness_toward: {},
    advisor_model: '', advisor_remote: false, asks_per_hour: 20 },
  context_max_age_s: 1800, public_enabled: false, public_owner_name: 'never', public_budget: { per_hour: 40, per_day: 200 } });
function fresh() {
  return { ok: true, sfx_emoji: false, limits: copy(LIMITS),
    discord: { enabled: false, token_present: false, token_hint: '', allowed_users: [], owner: '', owner_effective: '', listen: LISTEN() },
    telegram: { enabled: false, token_present: false, token_hint: '', allowed_users: [] },
    last_chat: null,
    live: { discord: { enabled: false, connected: false, name: '', error: '', listen: 'off', tripped: {}, quiet: {}, advisors: {}, owner: 'not set',
                       blocked: {}, paused: {}, public_ready: { owner: false, brain: false, check: false } },
            telegram: { enabled: false, connected: false, name: '', error: '' } },
    brain: true, light: { level: 'ok', detail: '' }, discord_library: true, config_path: 'config/messengers.json' };
}
function dm() {          // someone who uses DMs only: one id on the list, and it is saved as the owner
  const s = fresh();
  Object.assign(s.discord, { enabled: true, token_present: true, token_hint: '…0000', allowed_users: [ID.me], owner: ID.me, owner_effective: ID.me });
  Object.assign(s.live.discord, { enabled: true, connected: true, name: '@amika', owner: 'set', public_ready: { owner: true, brain: true, check: false } });
  s.last_chat = { platform: 'discord', chat_id: '5', label: 'Discord DM with @sam', his: true };
  return s;
}
function upgrade() {     // the same, saved by v1.1.3: no owner saved, the only id on the list is taken for him
  const s = dm();
  s.discord.owner = '';
  s.live.discord.owner = 'the only allowed account';
  return s;
}
function listening() {
  const s = dm();
  Object.assign(s.discord.listen, { enabled: true, nicknames: ['Ami, the brave', 'Amika'], continue_window_s: 300 });
  s.live.discord.listen = 'on';
  return s;
}
function opened() {      // two channels open to everyone (one switched itself off, one closed), one with rules of its own
  const s = listening(), L = s.discord.listen;
  Object.assign(L, { public_enabled: true, never_say: 5,
    post_check: { advisor: 'brain', advisor_model: '', advisor_url: '', advisor_remote: false, caution: 0.7 },
    places: { [ID.ask]: { hear: 'humans' }, [ID.comp]: { hear: 'humans', muted: [ID.muted], later_key: 'kept' }, [ID.unknown]: {} } });
  Object.assign(s.live.discord, { tripped: { [ID.comp]: '3 accounts made quiet for held-back answers within 600 s' },
    blocked: { [ID.ask]: 'her brain is older than this service: update and restart OpenAmika' }, quiet: { [ID.comp]: 2 },
    public_ready: { owner: true, brain: true, check: true } });
  return s;
}
function everything() {  // all on: Telegram online, chime-in, open channels, a deaf server, the intent warning
  const s = opened(), L = s.discord.listen;
  s.sfx_emoji = true;
  Object.assign(s.telegram, { enabled: true, token_present: true, token_hint: '…9f3a', allowed_users: ['123456789'] });
  s.live.telegram = { enabled: true, connected: true, name: '@amika_bot', error: '' };
  Object.assign(L.chime, { enabled: true, advisor: 'brain', eagerness_toward: { kiri: 0.3 } });
  L.servers = { [ID.sam]: { only_places: true } };
  s.live.discord.listen = 'mention-only: the Message Content Intent is not granted';
  return s;
}
const SAVED = () => ({ restarted: [], reopened: [], unread: [], changed: {}, never_say: null });
const CHANNELS = { ok: true, connected: true, servers: [
  { id: ID.meka, name: 'MekaHime community', channels: [
    { id: ID.ask, name: 'ask-amika', kind: 'text', category: '', parent_id: '', parent: '', can_send: true, can_read_history: true },
    { id: ID.comp, name: 'companions', kind: 'text', category: '', parent_id: '', parent: '', can_send: true, can_read_history: true },
    { id: ID.news, name: 'announcements', kind: 'news', category: '', parent_id: '', parent: '', can_send: false, can_read_history: true },
    { id: ID.help, name: 'help', kind: 'thread', category: '', parent_id: ID.ask, parent: 'ask-amika', can_send: true, can_read_history: true },
    { id: ID.lounge, name: 'lounge', kind: 'voice', category: '', parent_id: '', parent: '', can_send: true, can_read_history: true }] },
  { id: ID.sam, name: "Sam's place", channels: [
    { id: ID.general, name: 'general', kind: 'text', category: 'Chat', parent_id: '', parent: '', can_send: true, can_read_history: true },
    { id: ID.chat, name: 'amika-chat', kind: 'text', category: 'Chat', parent_id: '', parent: '', can_send: true, can_read_history: true }] }] };
const LONG_CHANNELS = copy(CHANNELS);
LONG_CHANNELS.servers[0].name = 'The Very Long Name of a Community That Goes On and On and On';
LONG_CHANNELS.servers[0].channels[0].name = 'questions-for-amika-about-anything-at-all-that-comes-to-mind';
LONG_CHANNELS.servers[1].channels[0].name = 'general-chat-for-everyone-who-joined-this-server-in-twenty-six';
const MODELS = { ok: true, selections: { surface: 'deepseek-flash', deep: 'deepseek-flash', reflection: 'deepseek-flash', memory_write: 'deepseek-flash' },
  options: { surface: [      // as brain/f_roles.py's view lists them: an option with a config has its model
    { key: 'deepseek-flash', name: 'DeepSeek V4.1 Flash', transport: 'openrouter', model: 'deepseek/deepseek-v4.1-flash' },
    { key: 'glm-5', name: 'GLM-5', transport: 'openrouter', model: 'z-ai/glm-5' },
    { key: 'surface:ollama:gemma3:27b', name: 'gemma3:27b', transport: 'ollama', model: 'gemma3:27b' },
    { key: 'gemini-native', name: 'Gemini (native)', transport: 'native', model: 'gemini', provider: 'native' },
    { key: 'retired-model', name: 'Retired', transport: 'openrouter', provider: 'openrouter', disabled: true, disabled_reason: 'not offered' }] },
  presets: [] };
const CONVERSATION = { ok: true, silence_remarks: 'normal', choices: ['off', 'rare', 'normal'], interval_s: 300,
  tts_first_audio_timeout_ms: 2000, tts_sentence_timeout_ms: 8000, repeat_filter: true };
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.webp': 'image/webp', '.woff2': 'font/woff2' };

async function openSetup(t, options = {}) {
  const fx = { status: options.status || dm(), down: !!options.down, channels: options.channels || CHANNELS,
    conversation: options.conversation || CONVERSATION, posts: [], confirm: options.confirm !== false, dialogs: [], onPost: {} };
  const context = await browser.newContext({ viewport: options.viewport || { width: 1280, height: 900 }, reducedMotion: 'reduce' });
  t.after(() => context.close());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  t.after(() => assert.deepEqual(errors, [], 'no browser script errors'));
  page.on('dialog', (d) => { fx.dialogs.push(d.message()); return fx.confirm ? d.accept() : d.dismiss(); });
  if (options.clock) await page.clock.install();
  const host = options.host || 'localhost';              // another name stands for a phone over Tailscale
  await page.route('**/*', async (route) => {
    const request = route.request(), url = new URL(request.url()), p = url.pathname;
    if (url.hostname !== host) return route.fulfill({ body: '', contentType: 'text/css' });
    if (p === '/setup' || p.startsWith('/ui/')) {
      const f = path.join(root, p === '/setup' ? 'ui/setup.html' : p.slice(1));
      try { return route.fulfill({ body: await fs.readFile(f), contentType: TYPES[path.extname(f)] || 'application/octet-stream' }); }
      catch (_) { return route.fulfill({ status: 404, body: '' }); }
    }
    if (request.method() === 'POST') {
      let json = null;
      try { json = JSON.parse(request.postData() || 'null'); } catch (_) {}
      const record = { url: p, headers: request.headers(), body: request.postData(), json };
      fx.posts.push(record);
      const answer = fx.onPost[p] ? await fx.onPost[p](json, fx) : null;
      if (answer) return route.fulfill(answer);
      if (p === '/api/build_f/messengers') return route.fulfill({ json: { ...copy(fx.status), saved: SAVED() } });
      return route.fulfill({ json: { ok: true } });
    }
    if (p === '/api/build_f/messengers') {
      return fx.down ? route.fulfill({ status: 503, json: { detail: 'The messengers service is not running (launch.py starts it).' } })
        : route.fulfill({ json: copy(fx.status) });
    }
    if (p === '/api/build_f/messengers/channels') return route.fulfill({ json: copy(fx.channels) });
    if (p === '/api/build_f/models') return route.fulfill({ json: copy(MODELS) });
    if (p === '/api/build_f/conversation') return route.fulfill({ json: copy(fx.conversation) });
    return route.fulfill({ json: {} });
  });
  await page.goto('http://' + host + ':53998/setup');
  if (!options.down) await filled(page);
  return { page, fx };
}
const filled = (page) => page.waitForFunction(() => !document.getElementById('msgFields').disabled);
const saves = (fx) => fx.posts.filter((r) => r.url === '/api/build_f/messengers');
async function until(condition, what) {
  const end = Date.now() + 10000;
  while (!condition()) {
    if (Date.now() > end) throw new Error('timed out waiting for ' + what);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}
const toastSays = (page, text) => page.waitForFunction((text) => {
  const node = document.querySelector('.oa-toast');
  return !!node && node.classList.contains('show') && node.textContent === text;
}, text);
const flip = (page, id) => page.click('#' + id + ' + .track');
const text = (page, selector) => page.$eval(selector, (node) => node.textContent);
const shown = (page, selector) => page.isVisible(selector);
const checked = (page, id) => page.$eval('#' + id, (node) => node.checked);
async function row(page, list, id) {
  await page.waitForSelector('#' + list + ' [data-open="' + id + '"]');
  return page.$eval('#' + list + ' [data-id="' + id + '"]', (node) => ({
    name: node.querySelector('.msg-chan').textContent, state: (node.querySelector('p') || {}).textContent || '',
    buttons: [...node.querySelectorAll('.btn')].map((b) => b.textContent) }));
}
async function editor(page, list, id) {
  await page.click('#' + list + ' [data-open="' + id + '"]');
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
}
const sheetClosed = (page) => page.waitForFunction(() => !document.getElementById('msgSheet').open);
// The editor closed by `action`, and the page's close handler has run: the dialog fires its close event in a task of
// its own after `open` is false, and only that handler lets the editor go (the add select's blur then clears what was
// half chosen). A listener added now runs after the page's own, which was added when the page loaded.
async function sheetClosedBy(page, action) {
  await page.evaluate(() => {
    window.sheetCloseHandled = false;
    document.getElementById('msgSheet').addEventListener('close', () => { window.sheetCloseHandled = true; }, { once: true });
  });
  await action();
  await page.waitForFunction(() => window.sheetCloseHandled === true && !document.getElementById('msgSheet').open);
}

test('the text card is disabled until the first status arrives, then fills once', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening(), down: true, clock: true });
  await page.waitForFunction(() => !document.getElementById('msgAlert').hidden);
  assert.equal(await text(page, '#msgAlert'), 'The messengers service is not answering, so nothing here can be changed yet. launch.py starts it; this card fills in when it is up.');
  const gap = await page.evaluate(() => document.getElementById('msgAlert').getBoundingClientRect().top - document.getElementById('msgIntro').getBoundingClientRect().bottom);
  assert.ok(gap >= 8, 'the alert stands apart from the card\'s opening words, not as one block with them: ' + gap);
  assert.equal(await page.$eval('#msgFields', (node) => node.disabled), true);
  assert.equal(await page.$eval('#msgSave', (node) => node.matches(':disabled')), true);
  assert.equal(await page.inputValue('#msgDiscordNames'), '');
  assert.deepEqual(await page.evaluate(() => ['Discord', 'Telegram'].map((b) => [document.getElementById('msg' + b + 'State').textContent, document.getElementById('msg' + b + 'Dot').className])),
    [['Not known now.', 'dot'], ['Not known now.', 'dot']], 'no "Checking…" that never ends');
  fx.down = false;
  await page.clock.fastForward(10000);                 // the card's poll
  await filled(page);
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Ami, the brave\nAmika');
  assert.equal(await page.inputValue('#msgDiscordUsers'), ID.me);
  assert.equal(await checked(page, 'msgDiscordOn'), true);
  assert.equal(await page.isHidden('#msgAlert'), true);
  // a save from a card that filled late sends what was typed and nothing else: her names, the list and the switch stay
  await page.fill('#msgDiscordToken', 'a-new-token');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { token: 'a-new-token' } });
});

test('an untouched card sends nothing on save', async (t) => {
  for (const status of [dm(), upgrade(), everything()]) {
    const { page, fx } = await openSetup(t, { status });
    // the toast's live region is on the page before the first toast, so a screen reader reads out the first one too
    assert.deepEqual(await page.$$eval('.oa-toast', (all) => all.map((node) => [node.getAttribute('role'), node.textContent])), [['status', '']]);
    await page.click('#msgSave');
    await toastSays(page, 'Nothing changed yet.');
    assert.equal(await page.$eval('.oa-toast', (node) => node.getAttribute('role')), 'status');
    assert.equal(fx.posts.length, 0);
    assert.equal(await page.isHidden('#msgNote'), true);
  }
});

test('a saved value the page would not take as typed blocks no save', async (t) => {
  // the service keeps any key in eagerness_toward, and a decision server may be chosen with no address saved
  const status = opened(), L = status.discord.listen;
  Object.assign(L.chime, { enabled: true, advisor: 'decide', advisor_url: '', eagerness_toward: { 'kiri-chan': 0.3, '李明': -0.2, 'kiri chan': 0.1 } });
  Object.assign(L.post_check, { advisor: 'decide', advisor_url: '' });
  const { page, fx } = await openSetup(t, { status });
  assert.equal(await shown(page, '#msgCheckUrl'), true);
  assert.equal(await page.inputValue('#msgToward'), '@kiri-chan 0.3\n@李明 -0.2\n@kiri chan 0.1');
  assert.equal(await page.isHidden('#msgNote'), true, 'an untouched card is not unsaved');
  await page.click('#msgSave');
  await toastSays(page, 'Nothing changed yet.');
  assert.equal(fx.posts.length, 0);
  assert.equal(await page.$$eval('#msgCard [aria-invalid="true"]', (all) => all.length), 0);
  await page.fill('#msgDiscordToken', 'a-new-token');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the token save');
  assert.deepEqual(saves(fx)[0].json, { discord: { token: 'a-new-token' } });
  await toastSays(page, 'Saved.');
  // a line added under them: the saved keys go back as they are, a new key is still a user id or a handle
  assert.equal(await page.$eval('#msgListenMore', (node) => node.open), false, 'no error opened the disclosure');
  await page.click('#msgListenMore > summary');
  await page.fill('#msgToward', '@kiri-chan 0.3\n@李明 -0.2\n@kiri chan 0.1\n@kiri-kun 0.2');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgTowardError') || {}).textContent === 'Line 4: a user id or @handle, a space, then a number from -1 to 1.');
  assert.equal(await text(page, '#msgNote'), 'Not saved: 1 field needs a look.');
  await page.fill('#msgToward', '@kiri-chan 0.3\n@李明 -0.2\n@kiri chan 0.1\n@Sam 0.5');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 2, 'the second save');
  assert.deepEqual(saves(fx)[1].json, { discord: { listen: { chime: { eagerness_toward: { 'kiri-chan': 0.3, '李明': -0.2, 'kiri chan': 0.1, sam: 0.5 } } } } });
});

test('a save sends only the changed keys', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening() });
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Ami, the brave\nAmika', 'one name per line, the comma inside a name kept');
  await flip(page, 'msgSfxOn');
  assert.equal(await text(page, '#msgNote'), 'Not saved yet.');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the first save');
  assert.equal(saves(fx)[0].body, '{"sfx_emoji":true}');
  assert.equal(saves(fx)[0].body.length, 18);
  assert.equal(saves(fx)[0].headers['x-build-f-action'], 'messengers');
  assert.equal(saves(fx)[0].headers['content-type'], 'application/json');
  await toastSays(page, 'Saved.');
  await page.fill('#msgDiscordNames', 'Ami, the brave\nAmika\nAmi');
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 2, 'the second save');
  assert.deepEqual(saves(fx)[1].json, { discord: { listen: { nicknames: ['Ami, the brave', 'Amika', 'Ami'] } } });
});

test('what is typed while a save runs stays', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening() });
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  fx.onPost['/api/build_f/messengers'] = async (json) => {
    await held;
    const s = listening();
    s.discord.listen.nicknames = json.discord.listen.nicknames;
    return { json: { ...s, saved: { ...SAVED(), restarted: ['discord'] } } };
  };
  await page.fill('#msgDiscordNames', 'Amika\nAmi');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  await page.waitForFunction(() => document.getElementById('msgSave').textContent === 'Saving…');
  await page.fill('#msgDiscordNames', 'Amika\nAmi\nKiri');   // the box that was sent
  await page.fill('#msgDiscordUsers', ID.me + ', ' + ID.friend);   // a box that was not
  release();
  await toastSays(page, 'Saved. Her Discord bot is reconnecting.');
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Amika\nAmi\nKiri');
  assert.equal(await page.inputValue('#msgDiscordUsers'), ID.me + ', ' + ID.friend);
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.');
  fx.onPost['/api/build_f/messengers'] = null;
  await page.click('#msgSave');
  await until(() => saves(fx).length === 2, 'the second save');
  assert.deepEqual(saves(fx)[1].json, { discord: { allowed_users: [ID.me, ID.friend], listen: { nicknames: ['Amika', 'Ami', 'Kiri'] } } },
    'the later names are compared with what the first save stored');
});

test('the bot token is write only', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm() });
  assert.equal(await text(page, '#msgDiscordHint'), '(saved …0000)');
  assert.equal(await page.inputValue('#msgDiscordToken'), '');
  assert.equal(await page.getAttribute('#msgDiscordToken', 'placeholder'), 'blank keeps the saved one');
  assert.equal(await page.getAttribute('#msgTelegramToken', 'placeholder'), "paste the bot's token");
  await page.fill('#msgDiscordToken', 'MTIzNDU2.secret-token-text');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { token: 'MTIzNDU2.secret-token-text' } });
  await toastSays(page, 'Saved.');
  assert.equal(await page.inputValue('#msgDiscordToken'), '');
  assert.ok(!(await page.evaluate(() => document.documentElement.outerHTML)).includes('secret-token-text'));
  const stored = await page.evaluate(() => ({ keys: [...Object.keys(localStorage), ...Object.keys(sessionStorage)], all: JSON.stringify({ ...localStorage, ...sessionStorage }) }));
  assert.deepEqual(stored.keys.filter((key) => key !== 'openamika-ui-mode'), [], 'the card keeps nothing in the browser');
  assert.ok(!stored.all.includes('secret-token-text'));
  await flip(page, 'msgSfxOn');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 2, 'the second save');
  assert.deepEqual(saves(fx)[1].json, { sfx_emoji: true }, 'the token is sent once');
});

test('forget the token asks first and sends clear_token only', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm(), confirm: false });
  await page.click('#msgDiscordClear');
  await until(() => fx.dialogs.length === 1, 'the question');
  assert.equal(fx.dialogs[0], 'Forget the Discord bot token? Her Discord bot goes offline until you paste one again.');
  assert.equal(fx.posts.length, 0);
  fx.confirm = true;
  fx.onPost['/api/build_f/messengers'] = () => {
    const s = dm();
    Object.assign(s.discord, { enabled: false, token_present: false, token_hint: '' });
    return { json: { ...s, saved: SAVED() } };
  };
  await page.focus('#msgDiscordClear');                 // from the keyboard: the button goes, the focus stays near
  await page.keyboard.press('Enter');
  await until(() => saves(fx).length === 1, 'the act');
  assert.deepEqual(saves(fx)[0].json, { discord: { clear_token: true } });
  await toastSays(page, 'Discord token forgotten.');
  assert.equal(await page.isHidden('#msgDiscordClear'), true);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgDiscordToken');
});

test('the owner field fills, offers the listed id, and refuses letters', async (t) => {
  let { page, fx } = await openSetup(t, { status: dm() });
  assert.equal(await page.inputValue('#msgDiscordOwner'), ID.me);
  assert.equal(await page.isHidden('#msgDiscordOwnerUse'), true);
  assert.equal(await text(page, '#msgDiscordOwnerHint'), 'This account is you. Anyone else on the list is a guest: none of your talks, memories or tools.');
  ({ page, fx } = await openSetup(t, { status: upgrade() }));
  assert.equal(await shown(page, '#msgDiscordOwnerUse'), true);
  assert.equal(await page.getAttribute('#msgDiscordOwner', 'placeholder'), 'your user id');
  assert.equal(await text(page, '#msgDiscordOwnerHint'), 'Empty, so she takes ' + ID.me + ', the only id on your list, for you.');
  assert.equal(await text(page, '#msgDiscordState'), 'Online as @amika.');
  await page.click('#msgDiscordOwnerUse');
  assert.equal(await page.inputValue('#msgDiscordOwner'), ID.me);
  assert.equal(await page.isHidden('#msgDiscordOwnerUse'), true);
  assert.equal(await text(page, '#msgNote'), 'Not saved yet.', 'an owner already on the list reconnects nothing');
  fx.onPost['/api/build_f/messengers'] = () => ({ json: { ...dm(), saved: SAVED() } });
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { owner: ID.me } });
  await toastSays(page, 'Saved.');
  assert.equal(await page.inputValue('#msgDiscordOwner'), ID.me);
  await page.fill('#msgDiscordOwner', ID.friend);
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.', 'an owner not on the list is put there');
  await page.fill('#msgDiscordOwner', 'sam');
  await page.click('#msgSave');
  await page.waitForSelector('#msgDiscordOwnerError');
  assert.equal(await text(page, '#msgDiscordOwnerError'), 'A Discord user id is digits only, like 123456789012345678.');
  assert.equal(await page.getAttribute('#msgDiscordOwner', 'aria-invalid'), 'true');
  assert.equal(await text(page, '#msgNote'), 'Not saved: 1 field needs a look.');
  assert.equal(saves(fx).length, 1);
});

test('never say adds lines, refuses short ones and never shows the saved list', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  assert.equal(await page.inputValue('#msgNeverSay'), '');
  assert.equal(await text(page, '#msgNeverSayCount'), '(5 saved)');
  // with entries saved, no grey example names where the saved ones would be (they are never shown)
  assert.equal(await page.getAttribute('#msgNeverSay', 'placeholder'), 'Type more, one per line', 'one entry per line, not a comma list');
  await page.fill('#msgNeverSay', 'Bo');
  await page.click('#msgSave');
  await page.waitForSelector('#msgNeverSayError');
  assert.equal(await text(page, '#msgNeverSayError'), 'Line 1 is too short: at least 3 characters (2 in Chinese, Japanese or Korean).');
  await page.fill('#msgNeverSay', 'Bo\nLi');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgNeverSayError') || {}).textContent === 'Lines 1 and 2 are too short: at least 3 characters (2 in Chinese, Japanese or Korean).');
  assert.equal(fx.posts.length, 0, 'short lines never reach the service, so the saved list is never emptied by them');
  await page.fill('#msgNeverSay', 'ßa\nBo');               // the service folds ß to "ss": three characters
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgNeverSayError') || {}).textContent === 'Line 2 is too short: at least 3 characters (2 in Chinese, Japanese or Korean).');
  assert.equal(fx.posts.length, 0);
  // Discord's marks, emoji and accents are not counted, as the service compares an entry (core._said_forms): it
  // would refuse the whole save for such a line, so the page names it first. Its dashes and digits still count.
  await page.fill('#msgNeverSay', '**Al**\n555–0199\n\u{1F600}\u{1F600}\u{1F600}\nJosé');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgNeverSayError') || {}).textContent === 'Lines 1 and 3 are too short: at least 3 characters (2 in Chinese, Japanese or Korean).');
  assert.equal(fx.posts.length, 0);
  await page.fill('#msgNeverSay', '李明\nRiver Road, Elmwood');
  assert.equal(await page.$('#msgNeverSayError'), null);
  assert.equal(await text(page, '#msgNeverSayHint'), 'Line 2 has a comma. Each line is one entry: split it if these are several.');
  assert.equal(await page.$eval('#msgNeverSayHint', (node) => node.classList.contains('msg-warn')), true);
  fx.onPost['/api/build_f/messengers'] = () => {
    const s = opened();
    s.discord.listen.never_say = 7;
    return { json: { ...s, saved: { ...SAVED(), never_say: { added: 2, total: 7, not_added: [] } } } };
  };
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { never_say_add: ['李明', 'River Road, Elmwood'] } } });
  await toastSays(page, 'Saved. 2 entries added, 7 in all.');
  assert.equal(await page.inputValue('#msgNeverSay'), '');
  assert.equal(await text(page, '#msgNeverSayCount'), '(7 saved)');
  const html = await page.evaluate(() => document.documentElement.outerHTML);
  assert.ok(!html.includes('River Road') && !html.includes('李明'));
});

test('clear the saved list asks first and sends clear_never_say', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  fx.onPost['/api/build_f/messengers'] = () => {
    const s = opened();
    s.discord.listen.never_say = 0;
    return { json: { ...s, saved: SAVED() } };
  };
  await page.focus('#msgNeverSayClear');
  await page.keyboard.press('Enter');
  await until(() => saves(fx).length === 1, 'the act');
  assert.deepEqual(fx.dialogs, ['Clear all 5 never-say entries? They cannot be shown or brought back.']);
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { clear_never_say: true } } });
  await toastSays(page, 'Never-say list cleared.');
  assert.equal(await page.isHidden('#msgNeverSayClear'), true);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgNeverSay', 'the focus stays near the list');
});

test('a number box refuses a value out of range and an emptied one sends the usual value', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening() });
  assert.equal(await page.$eval('#msgListenMore', (node) => node.open), false);
  await page.$eval('#msgWindow', (node) => { node.value = '99999'; node.dispatchEvent(new Event('input', { bubbles: true })); });
  await page.click('#msgSave');
  await page.waitForSelector('#msgWindowError');
  assert.equal(await text(page, '#msgWindowError'), 'A number from 0 to 3600.');
  assert.equal(await page.$eval('#msgListenMore', (node) => node.open), true);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgWindow');
  assert.equal(await page.isHidden('#msgWindowHint'), true, 'the error stands in the place of the hint');
  assert.equal(fx.posts.length, 0);
  await page.fill('#msgWindow', '');
  assert.equal(await page.isVisible('#msgWindowHint'), true);
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { continue_window_s: 180 } } });
});

test('a number box takes its range and its usual value from the service', async (t) => {
  const status = listening();
  status.limits.listen.continue_window_s = [0, 7200, 240];
  const { page, fx } = await openSetup(t, { status });
  assert.equal(await page.getAttribute('#msgWindow', 'max'), '7200');
  await page.click('#msgListenMore > summary');
  await page.fill('#msgWindow', '9000');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgWindowError') || {}).textContent === 'A number from 0 to 7200.');
  await page.fill('#msgWindow', '');
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { continue_window_s: 240 } } });
});

test('listening shows its rows and joining in picks her own model', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm() });
  assert.equal(await page.isHidden('#msgListenRows'), true);
  assert.equal(await text(page, '#msgListenHint'), 'Off: in a server she answers only an @mention from someone on your list.');
  await flip(page, 'msgListenOn');
  for (const selector of ['#msgDiscordNames', '#msgChimeOn + .track', '#msgListenMore > summary']) assert.equal(await shown(page, selector), true, selector);
  assert.equal(await page.isHidden('#msgChimeRows'), true);
  await flip(page, 'msgChimeOn');
  assert.equal(await page.inputValue('#msgChimeBy'), 'brain');
  assert.deepEqual(await page.$$eval('#msgChimeBy option', (o) => o.map((x) => x.textContent)), ['Her own model', 'My own decision server']);
  assert.equal(await shown(page, '#msgChimeModel'), true);
  assert.equal(await page.isHidden('#msgChimeUrlField'), true);
  assert.equal(await text(page, '#msgChimeModelHint'), "DeepSeek V4.1 Flash. Each question sends the channel's last few messages, names included, to its provider.");
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { enabled: true, chime: { enabled: true, advisor: 'brain' } } } });
});

test('runs on offers only the models her brain can ask, and a saved one it cannot is gone', async (t) => {
  const status = listening();
  Object.assign(status.discord.listen.chime, { enabled: true, advisor: 'brain' });
  status.discord.listen.post_check = { advisor: 'brain', advisor_model: 'retired-model', advisor_url: '', advisor_remote: false, caution: 0.7 };
  const { page } = await openSetup(t, { status });
  await page.waitForFunction(() => document.querySelectorAll('#msgChimeModel option').length > 1);
  // her quick model first, then the switched-on options with a model of their own: no native, no disabled one
  assert.deepEqual(await page.$$eval('#msgChimeModel option', (o) => o.map((x) => [x.value, x.textContent, x.disabled])),
    [['', 'Her quick model', false], ['glm-5', 'GLM-5', false], ['surface:ollama:gemma3:27b', 'gemma3:27b · Ollama', false]]);
  assert.deepEqual(await page.$$eval('#msgCheckModel option', (o) => o.map((x) => x.value)),
    ['', 'glm-5', 'surface:ollama:gemma3:27b', 'retired-model']);
  assert.equal(await page.$eval('#msgCheckModel', (node) => node.selectedOptions[0].textContent), 'Gone: retired-model');
  assert.equal(await text(page, '#msgCheckModelHint'), 'That model is not offered any more: choose another.');
});

test('a decision server address is checked and a remote one is confirmed', async (t) => {
  const status = listening();
  Object.assign(status.discord.listen.chime, { enabled: true, advisor: 'brain' });
  const { page, fx } = await openSetup(t, { status, confirm: false });
  await page.selectOption('#msgChimeBy', 'decide');
  assert.equal(await shown(page, '#msgChimeUrl'), true);
  assert.equal(await page.$eval('#msgChimeWait', (node) => node.value), '2', 'the wait follows the new advisor');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgChimeUrlError') || {}).textContent === "Enter your decision server's address.");
  await page.fill('#msgChimeUrl', 'ftp://x');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgChimeUrlError') || {}).textContent === 'Write the address with http:// or https://, like http://127.0.0.1:8610/v1.');
  await page.fill('#msgChimeUrl', 'http://user:pw@h');
  await page.click('#msgSave');
  await page.waitForFunction(() => (document.getElementById('msgChimeUrlError') || {}).textContent === 'Leave the user name and password out of the address.');
  await page.fill('#msgChimeUrl', 'http://10.0.0.5:8610/v1');
  assert.equal(await text(page, '#msgChimeUrlHint'), "Not on this PC: the channel's last few messages are sent there.");
  await page.click('#msgSave');
  await until(() => fx.dialogs.length === 1, 'the question');
  assert.equal(fx.dialogs[0], "10.0.0.5 is not this PC. Send the channel's last few messages there?");
  assert.equal(fx.posts.length, 0, 'No keeps the card unsaved');
  fx.confirm = true;
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { chime: { advisor: 'decide', advisor_url: 'http://10.0.0.5:8610/v1', advisor_remote: true } } } });
});

test('test asks the saved advisor and says the answer', async (t) => {
  const status = opened();
  Object.assign(status.discord.listen.chime, { enabled: true, advisor: 'brain' });
  const { page, fx } = await openSetup(t, { status });
  await page.selectOption('#msgChimeModel', 'glm-5');
  await page.click('#msgChimeTest');
  await toastSays(page, 'Save first: Test asks the saved advisor.');
  assert.equal(fx.posts.length, 0);
  await page.selectOption('#msgChimeModel', '');
  fx.onPost['/api/build_f/messengers/advisor_test'] = () => ({ json: { ok: true, use: 'chime', advisor: 'brain', model: 'deepseek/deepseek-v4.1-flash', answered: true, ms: 640, why: null } });
  await page.click('#msgChimeTest');
  await toastSays(page, 'Answered in 640 ms.');
  assert.equal(fx.posts.length, 1);
  assert.equal(fx.posts[0].url, '/api/build_f/messengers/advisor_test');
  assert.deepEqual(fx.posts[0].json, { use: 'chime' });
  assert.equal(fx.posts[0].headers['x-build-f-action'], 'messengers');
  fx.onPost['/api/build_f/messengers/advisor_test'] = () => ({ json: { ok: true, use: 'post', advisor: 'brain', model: null, answered: false, ms: 8004, why: 'no answer within 8 s' } });
  await page.click('#msgCheckTest');
  await toastSays(page, 'No answer within 8 s.');                     // not "No answer: no answer within 8 s."
  assert.deepEqual(fx.posts[1].json, { use: 'post' });
  fx.onPost['/api/build_f/messengers/advisor_test'] = () => ({ json: { ok: true, use: 'post', advisor: 'brain', model: null, answered: false, ms: 3, why: 'its answer holds no probability' } });
  await page.click('#msgCheckTest');
  await toastSays(page, 'No answer: its answer holds no probability.');
});

test('open channels stay hidden until their switch is on, and the switch asks without an owner', async (t) => {
  const status = dm();
  Object.assign(status.discord, { owner: '', owner_effective: '', allowed_users: [ID.me, ID.friend] });
  status.live.discord.owner = 'not set';
  const { page, fx } = await openSetup(t, { status, confirm: false });
  assert.equal(await shown(page, '#msgPublicTitle'), true);
  assert.equal(await page.isHidden('#msgPublicRows'), true);
  assert.equal(await text(page, '#msgPublicHint'), 'Off. Anyone in a channel you open could talk to her, paid from your model account.');
  assert.equal(await text(page, '#msgDiscordOwnerHint'), 'She cannot tell which listed account is you, so every DM counts as yours. Enter your own id.');
  assert.equal(await text(page, '#msgDiscordState'), 'Online as @amika. 1 thing below needs a look.');
  await flip(page, 'msgPublicOn');
  assert.equal(await shown(page, '#msgPublicRows'), true);
  await page.click('#msgSave');
  await until(() => fx.dialogs.length === 1, 'the question');
  assert.equal(fx.dialogs[0], 'Channels open to everyone stay closed until she knows which account is you. Switch them on anyway?');
  assert.equal(fx.posts.length, 0);
  fx.confirm = true;
  await page.click('#msgSave');
  await until(() => saves(fx).length === 1, 'the save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { public_enabled: true } } });
});

test('a channel row names the channel and shows why it is off', async (t) => {
  const { page } = await openSetup(t, { status: opened() });
  const ask = await row(page, 'msgOpen', ID.ask);
  assert.equal(ask.name, '#ask-amika · MekaHime community');
  assert.equal(ask.state, 'Closed: her brain is older than this service: update and restart OpenAmika.');
  const comp = await row(page, 'msgOpen', ID.comp);       // its reason counts the quiet accounts: not said twice
  assert.equal(comp.state, 'Switched itself off: 3 accounts made quiet for held-back answers within 600 s.');
  assert.deepEqual(comp.buttons, ['Switch back on']);
  const unknown = await row(page, 'msgRules', ID.unknown);
  assert.equal(unknown.name, 'Channel ' + ID.unknown + ' · not visible to her bot');
  assert.equal(unknown.state, 'Her bot cannot see this channel. Its rules are kept.');
  assert.deepEqual(await page.$$eval('#msgOpen [data-open]', (b) => b.map((x) => x.dataset.open)), [ID.ask, ID.comp]);
  assert.equal(await text(page, '#msgDiscordState'), 'Online as @amika. 2 things below need a look.');
  assert.equal(await page.$eval('#msgOpen', (node) => node.getAttribute('role')), 'list');
  assert.equal(await page.$eval('#msgOpen [data-open]', (node) => node.getAttribute('aria-haspopup')), 'dialog');
});

test('switch back on sends reopen only and keeps unsaved edits', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  await page.fill('#msgDiscordNames', 'Amika\nAmi\nKiri');
  await page.click('#msgListenMore > summary');
  await page.fill('#msgWindow', '600');
  await page.click('#msgListenMore > summary');
  assert.equal(await page.$eval('#msgListenMore', (node) => node.open), false);
  await row(page, 'msgOpen', ID.comp);
  fx.onPost['/api/build_f/messengers'] = () => {
    const s = opened();
    s.live.discord.tripped = {};
    return { json: { ...s, saved: { ...SAVED(), reopened: [ID.comp] } } };
  };
  await page.focus('[data-reopen="' + ID.comp + '"]');
  await page.keyboard.press('Enter');
  await until(() => saves(fx).length === 1, 'the act');
  assert.deepEqual(saves(fx)[0].json, { discord: { reopen: [ID.comp] } });
  await toastSays(page, '#companions is switched back on.');
  assert.equal(await page.$('[data-reopen="' + ID.comp + '"]'), null);
  assert.equal(await page.evaluate(() => document.activeElement.dataset.open), ID.comp, 'the focus moves to the channel\'s row');
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Amika\nAmi\nKiri');
  assert.equal(await page.inputValue('#msgWindow'), '600');
  assert.equal(await page.$eval('#msgListenMore', (node) => node.open), true, 'a disclosure that holds an unsaved change opens');
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.');
});

test('adding a channel lists her bot\'s channels and leaves out listed ones', async (t) => {
  let { page } = await openSetup(t, { status: opened() });
  await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  const lists = await page.$eval('#msgOpenAdd', (select) => [...select.children].map((node) => node.tagName === 'OPTGROUP'
    ? { group: node.label, options: [...node.children].map((o) => o.textContent) } : node.textContent));
  assert.deepEqual(lists, ['Open a channel…',
    { group: 'MekaHime community', options: ['#announcements · she cannot write here', '#ask-amika › help', '#lounge (voice)'] },
    { group: "Sam's place", options: ['#general', '#amika-chat'] }, 'Paste a channel id…']);
  assert.equal(await page.isHidden('#msgOpenOffline'), true);
  ({ page } = await openSetup(t, { status: opened(), channels: { ok: true, connected: false, servers: [] } }));
  await page.waitForFunction(() => !document.getElementById('msgRulesOffline').hidden);
  assert.equal((await row(page, 'msgOpen', ID.ask)).name, 'Channel ' + ID.ask, 'an offline bot has not lost sight of a channel');
  assert.equal((await row(page, 'msgRules', ID.unknown)).state, '');
  assert.deepEqual(await page.$$eval('#msgRulesAdd option', (o) => o.map((x) => x.textContent)), ['Add a channel…', 'Paste a channel id…']);
  assert.equal(await text(page, '#msgRulesOffline'), 'Her bot is offline, so its channels cannot be listed: choose "Paste a channel id…".');
});

test('the add select moves with the arrow keys and opens on Enter', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening() });
  await page.waitForFunction(() => document.querySelectorAll('#msgRulesAdd optgroup').length === 2);
  const open = () => page.$eval('#msgSheet', (node) => node.open);
  await page.focus('#msgRulesAdd');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  assert.equal(await open(), false, 'an arrow key opens nothing');
  assert.equal(await page.inputValue('#msgRulesAdd'), ID.comp);
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#msgSheetTitle'), '#companions');
  await sheetClosedBy(page, () => page.keyboard.press('Escape'));   // the Tab below needs the editor let go
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgRulesAdd');
  assert.equal(await page.inputValue('#msgRulesAdd'), '', 'the label shows again');
  await page.keyboard.type('#g');                        // type-ahead: also only moves
  assert.equal(await open(), false);
  assert.equal(await page.inputValue('#msgRulesAdd'), ID.general);
  await page.keyboard.press('Tab');
  assert.equal(await page.inputValue('#msgRulesAdd'), '', 'nothing half chosen stays when the focus leaves');
  await page.focus('#msgRulesAdd');
  await page.keyboard.press('End');
  assert.equal(await page.inputValue('#msgRulesAdd'), 'paste');
  await page.keyboard.press(' ');
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#msgSheetTitle'), 'A channel by its id');
  await page.keyboard.press('Escape');
  await sheetClosed(page);
  await page.selectOption('#msgRulesAdd', ID.chat);       // a pick in the list opens at once
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#msgSheetTitle'), '#amika-chat');
  assert.equal(fx.posts.length, 0);
});

test('the editor of an open channel writes only what differs from the defaults', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  await row(page, 'msgOpen', ID.ask);
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await text(page, '#msgSheetTitle'), '#ask-amika');
  assert.equal(await text(page, '#msgSheetMeta'), 'MekaHime community · open to everyone');
  // the checklist finds nothing missing, but the service keeps the channel closed: the editor says so, as its row does
  assert.equal(await text(page, '#sheetReady'), 'Closed: her brain is older than this service: update and restart OpenAmika.');
  await page.click('#msgSheetSave');
  await sheetClosed(page);
  await toastSays(page, 'Nothing changed.');
  assert.equal(fx.posts.length, 0);
  await editor(page, 'msgOpen', ID.ask);
  await flip(page, 'sheetBots');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  assert.equal(saves(fx)[0].body, '{"discord":{"listen":{"place":{"' + ID.ask + '":{"hear":"humans","answer_bots":true}}}}}');
  await sheetClosed(page);
  await toastSays(page, '#ask-amika saved.');
  assert.equal(await page.evaluate(() => document.activeElement.dataset.open), ID.ask, 'the focus goes to the channel\'s row');
  await editor(page, 'msgOpen', ID.comp);
  await flip(page, 'sheetRemember');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 2, 'the second channel save');
  assert.deepEqual(saves(fx)[1].json, { discord: { listen: { place: { [ID.comp]: { hear: 'humans', muted: [ID.muted], later_key: 'kept', remember: true } } } } },
    'a key the page does not know is kept');
});

test('the editor asks before opening a channel that is not ready', async (t) => {
  const status = opened();
  status.discord.listen.post_check.advisor = 'never';
  status.live.discord.public_ready.check = false;
  const { page, fx } = await openSetup(t, { status, confirm: false });
  await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  await page.selectOption('#msgOpenAdd', ID.help);
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#msgSheetTitle'), '#ask-amika › help');
  assert.equal(await text(page, '#msgSheetMeta'), 'MekaHime community · opening to everyone');
  assert.equal(await page.isHidden('#msgSheetRemove'), true);
  assert.equal(await text(page, '#sheetReady'), 'Not ready: nothing checks her answers. She stays deaf here until a check is chosen.');
  assert.equal(await page.isHidden('#sheetCheck + .track'), true);
  await page.click('#msgSheetSave');
  await until(() => fx.dialogs.length === 1, 'the question');
  assert.equal(fx.dialogs[0], '#ask-amika › help is not ready: nothing checks her answers. Save it anyway? She stays deaf there until a check is chosen.');
  assert.equal(fx.posts.length, 0);
  assert.equal(await page.$eval('#msgSheet', (node) => node.open), true, 'Cancel keeps the editor open');
  await flip(page, 'sheetUnchecked');
  assert.equal(await text(page, '#sheetReady'), 'Ready: she knows which account is you, her answers are not checked and 5 never-say entries are saved.');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { place: { [ID.help]: { hear: 'humans', unchecked: true } } } } });
  assert.equal(fx.dialogs.length, 1, 'a ready channel is not asked about');
  await toastSays(page, '#ask-amika › help is open to everyone.');
});

test('a channel opened while her brain is not linked is not told to wait for an update', async (t) => {
  // the service says public_ready.brain false both while her brain is not linked and for an older brain; the editor
  // says "not linked" as the channel's row and the card's alert do
  for (const [linked, words] of [[false, 'her brain is not linked. She stays deaf here until her brain is linked.'],
    [true, 'her brain is older than this service. She stays deaf here until OpenAmika is updated and restarted.']]) {
    const status = opened();
    status.brain = linked;
    status.live.discord.public_ready.brain = false;
    const { page } = await openSetup(t, { status });
    await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
    await page.selectOption('#msgOpenAdd', ID.help);
    await page.waitForFunction(() => document.getElementById('msgSheet').open);
    assert.equal(await text(page, '#sheetReady'), 'Not ready: ' + words);
  }
});

test('a channel opened while open channels are switched on only in the card is not called open', async (t) => {
  const status = opened();
  status.discord.listen.public_enabled = false;
  const { page, fx } = await openSetup(t, { status });
  await flip(page, 'msgPublicOn');                       // not saved
  await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  await page.selectOption('#msgOpenAdd', ID.help);
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#sheetReady'), 'Not ready: “Channels open to everyone” is not saved yet. She stays deaf here until you save the card with it switched on.');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  assert.deepEqual(fx.dialogs, ['#ask-amika › help is not ready: “Channels open to everyone” is not saved yet. Save it anyway? She stays deaf there until you save the card with it switched on.']);
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { place: { [ID.help]: { hear: 'humans' } } } } }, 'the card\'s switch is not sent with it');
  await toastSays(page, '#ask-amika › help saved. She stays deaf there until you save the card with it switched on.');
  assert.equal(await checked(page, 'msgPublicOn'), true, 'the unsaved switch stays on');
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.');
});

test('the check switch of an open channel writes the waiver with it', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  await row(page, 'msgOpen', ID.ask);
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await checked(page, 'sheetCheck'), true);
  await flip(page, 'sheetCheck');
  assert.equal(await text(page, '#sheetCheckHint'), 'Her answers here are posted unchecked.');
  fx.onPost['/api/build_f/messengers'] = (json, fx) => {
    fx.status.discord.listen.places[ID.ask] = json.discord.listen.place[ID.ask];
    return { json: { ...copy(fx.status), saved: SAVED() } };
  };
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { place: { [ID.ask]: { hear: 'humans', post_check: { enabled: false }, unchecked: true } } } } });
  await sheetClosed(page);
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await checked(page, 'sheetCheck'), false);
  await flip(page, 'sheetCheck');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 2, 'the second channel save');
  assert.deepEqual(saves(fx)[1].json, { discord: { listen: { place: { [ID.ask]: { hear: 'humans' } } } } });
});

test('removing the last listed channel of a deaf server removes the server rule too', async (t) => {
  const status = listening();
  status.discord.listen.places = { [ID.general]: {} };
  status.discord.listen.servers = { [ID.sam]: { only_places: true } };
  const { page, fx } = await openSetup(t, { status });
  await row(page, 'msgRules', ID.general);
  await editor(page, 'msgRules', ID.general);
  assert.equal(await text(page, '#msgSheetMeta'), "Sam's place · people on your list");
  assert.equal(await checked(page, 'sheetOnly'), true);
  await page.click('#msgSheetRemove');
  await until(() => saves(fx).length === 1, 'the removal');
  assert.deepEqual(fx.dialogs, ["Remove the rules of #general? It then follows your general settings. It is the last listed channel on Sam's place, so she follows your general settings on that server again."]);
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { place: { [ID.general]: null }, server: { [ID.sam]: null } } } });
  await toastSays(page, '#general removed.');
});

test('the editor closes with Escape and returns the focus', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  await row(page, 'msgOpen', ID.ask);
  await page.focus('[data-open="' + ID.ask + '"]');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'sheetCheck', 'the focus starts on the editor\'s first control');
  await page.keyboard.press('Escape');
  await sheetClosed(page);
  await page.waitForFunction((id) => document.activeElement.dataset.open === id, ID.ask);
  assert.equal(fx.posts.length, 0);
});

test('a refusal is shown under the field it names', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm() });
  fx.onPost['/api/build_f/messengers'] = () => ({ status: 400, json: { detail: { code: 'discord.owner', message: 'Your own Discord user id is digits only, like 123456789012345678.' } } });
  await page.fill('#msgDiscordOwner', '123');
  await page.click('#msgSave');
  await page.waitForSelector('#msgDiscordOwnerError');
  assert.equal(await text(page, '#msgDiscordOwnerError'), 'Your own Discord user id is digits only, like 123456789012345678.');
  assert.equal(await page.getAttribute('#msgDiscordOwner', 'aria-invalid'), 'true');
  assert.equal(await page.getAttribute('#msgDiscordOwnerError', 'role'), 'alert');
  assert.match(await page.getAttribute('#msgDiscordOwner', 'aria-describedby'), /msgDiscordOwnerError/);
  assert.equal(await page.inputValue('#msgDiscordOwner'), '123');
});

test('a busy gateway is reported without losing typed values', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm() });
  fx.onPost['/api/build_f/messengers'] = () => ({ status: 409, json: { detail: { code: 'busy', message: 'Another change of the Text her card is still being applied. Try again in a moment.' } } });
  await flip(page, 'msgSfxOn');
  await page.fill('#msgDiscordToken', 'typed-token');
  await page.click('#msgSave');
  await toastSays(page, 'Another change is still being applied. Try again in a moment.');
  assert.equal(await checked(page, 'msgSfxOn'), true);
  assert.equal(await page.inputValue('#msgDiscordToken'), 'typed-token');
  assert.equal(await page.$eval('#msgSave', (node) => node.disabled), false);
});

test('the poll refreshes states but never an edited field', async (t) => {
  const { page, fx } = await openSetup(t, { status: listening(), clock: true });
  await page.fill('#msgDiscordNames', 'Amika\nKiri');
  const next = listening();
  next.discord.listen.nicknames = ['Ami'];
  next.discord.allowed_users = [ID.me, ID.friend];
  next.live.discord.name = '@amika2';
  fx.status = next;
  await page.focus('#msgDiscordToken');                  // the edited box no longer has the focus: only its edit keeps it
  await page.clock.fastForward(10000);
  await page.waitForFunction(() => document.getElementById('msgDiscordState').textContent === 'Online as @amika2.');
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Amika\nKiri');
  assert.equal(await page.inputValue('#msgDiscordUsers'), ID.me + ', ' + ID.friend);
  assert.equal(await text(page, '#msgNote'), 'Changed elsewhere since you opened this card. Saving sends only what you changed here.');
  assert.equal(fx.posts.length, 0);
  // the service stops answering: the state lines no longer show the last answer's words, and come back with it
  fx.down = true;
  await page.clock.fastForward(10000);
  await page.waitForFunction(() => !document.getElementById('msgAlert').hidden);
  assert.equal(await text(page, '#msgAlert'), 'The messengers service stopped answering. launch.py starts it; this card refreshes when it is up.');
  assert.equal(await text(page, '#msgDiscordState'), 'Not known now.');
  assert.equal(await page.getAttribute('#msgDiscordDot', 'class'), 'dot');
  assert.equal(await page.inputValue('#msgDiscordNames'), 'Amika\nKiri');
  fx.down = false;
  await page.clock.fastForward(10000);
  await page.waitForFunction(() => document.getElementById('msgDiscordState').textContent === 'Online as @amika2.');
  assert.equal(await page.isHidden('#msgAlert'), true);
  assert.equal(await page.getAttribute('#msgDiscordDot', 'class'), 'dot ok');
});

test('letting bots talk to her switched off takes their count of answers with it', async (t) => {
  const status = opened();
  status.discord.listen.places[ID.ask] = { hear: 'humans', answer_bots: true, bot_turns: 5 };
  const { page, fx } = await openSetup(t, { status });
  await row(page, 'msgOpen', ID.ask);
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await page.inputValue('#sheetBotTurns'), '5');
  await flip(page, 'sheetBots');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  // the service reads bot_turns only where answer_bots is on, and would name it "not read" otherwise
  assert.equal(saves(fx)[0].body, '{"discord":{"listen":{"place":{"' + ID.ask + '":{"hear":"humans"}}}}}');
});

test('ids of eighteen digits survive the round trip', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened() });
  await row(page, 'msgOpen', ID.comp);
  await editor(page, 'msgOpen', ID.comp);
  assert.equal(await page.inputValue('#sheetMuted'), ID.muted);
  await flip(page, 'sheetBots');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 1, 'the channel save');
  assert.ok(saves(fx)[0].body.includes('"muted":["' + ID.muted + '"]'));
  await sheetClosed(page);
  // typed ids past what a JavaScript number holds exactly go out digit for digit, as strings
  await editor(page, 'msgOpen', ID.comp);
  await page.fill('#sheetMuted', ID.muted + ', 9223372036854775807, 18446744073709551615');
  await page.click('#msgSheetSave');
  await until(() => saves(fx).length === 2, 'the second channel save');
  assert.ok(saves(fx)[1].body.includes('"muted":["' + ID.muted + '","9223372036854775807","18446744073709551615"]'), saves(fx)[1].body);
});

test('a deaf server has a row of its own, and the intent warning offers reconnect', async (t) => {
  const { page, fx } = await openSetup(t, { status: everything() });
  await page.waitForSelector('[data-hear="' + ID.sam + '"]');
  assert.equal(await page.$eval('#msgRules [data-id="' + ID.sam + '"] .msg-chan', (node) => node.textContent), "Sam's place · she hears nothing on this server");
  assert.equal(await shown(page, '#msgIntentItem'), true);
  assert.equal(await text(page, '#msgDiscordState'), 'Online as @amika. 3 things below need a look.');
  fx.onPost['/api/build_f/messengers'] = (json, fx) => {
    if (json.discord.listen) delete fx.status.discord.listen.servers;
    return { json: { ...copy(fx.status), saved: SAVED() } };
  };
  await page.focus('[data-hear="' + ID.sam + '"]');
  await page.keyboard.press('Enter');
  await until(() => saves(fx).length === 1, 'hear it again');
  assert.deepEqual(saves(fx)[0].json, { discord: { listen: { server: { [ID.sam]: null } } } });
  await toastSays(page, "She hears Sam's place again.");
  assert.equal(await page.$('[data-hear="' + ID.sam + '"]'), null);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgRulesAdd', 'the focus moves to the list\'s add select');
  await page.focus('#msgReconnect');
  await page.keyboard.press('Enter');
  await until(() => saves(fx).length === 2, 'reconnect');
  assert.deepEqual(saves(fx)[1].json, { discord: { reconnect: true } });
  await toastSays(page, 'Her Discord bot is reconnecting.');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'msgReconnect', 'the focus stays on a button that stays');
});

// ── layout: the measures of setup_ui.md section 15 ──
const SIZES = [[1440, 900], [1280, 900], [390, 844], [375, 667], [360, 740]];
function measureIn(sheet) {
  const root = document.getElementById(sheet ? 'msgSheet' : 'msgCard');
  const box = root.getBoundingClientRect(), cs = getComputedStyle(root);
  const innerL = box.left + parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth);
  const innerR = box.right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth);
  const visible = (node) => { const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !node.closest('[hidden]') && getComputedStyle(node).visibility !== 'hidden'; };
  const lines = (node) => {
    const mids = [];
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const range = document.createRange();
      range.selectNodeContents(n);
      for (const r of range.getClientRects()) if (r.width > 1) mids.push(r.top + r.height / 2);
    }
    mids.sort((a, b) => a - b);
    let count = 0, last = -1e9;
    for (const m of mids) { if (m - last > 8) count++; last = m; }
    return count;
  };
  const half = (x) => Math.round(x * 2) / 2;
  const left = {}, right = {}, wrapped = [];
  for (const node of root.querySelectorAll('p, h2, h3, .field > label, .msg-name, .msg-label, summary, .msg-chan, input, select, textarea, button')) {
    if (!visible(node) || node.matches('.oa-consent-actions > .btn')) continue;
    const r = node.getBoundingClientRect();
    const name = node.matches('.msg-set > select') ? node.parentElement.querySelector('.msg-name') : null;
    const trailing = node.matches('.msg-set > input, .msg-boxrow > .btn')
      || (name && Math.abs(name.getBoundingClientRect().top - r.top) < 20 && r.left > name.getBoundingClientRect().right);
    const where = trailing ? right : left, x = trailing ? half(innerR - r.right) : half(r.left - innerL);
    (where[x] = where[x] || []).push(node.id || node.tagName.toLowerCase() + ':' + (node.textContent || '').trim().slice(0, 24));
    if (!trailing && node.matches('h2, h3, .field > label, .msg-name, .msg-label, summary, .msg-chan') && lines(node) > 1) wrapped.push(node.textContent.trim());
  }
  for (const sw of root.querySelectorAll('.msg-set .switch, .msg-head .switch')) {
    if (!visible(sw)) continue;
    const x = half(innerR - sw.getBoundingClientRect().right);
    (right[x] = right[x] || []).push('switch');
  }
  const actions = [...root.querySelectorAll('.oa-consent-actions > .btn')].filter(visible).map((b) => Math.round(b.getBoundingClientRect().top));
  return { height: Math.round(box.height), width: Math.round(box.width), inner: innerR - innerL, left, right, wrapped, actions,
    overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth };
}
function edgesOk(m, wide, what) {
  const lefts = Object.keys(m.left).map(Number), rights = Object.keys(m.right).map(Number);
  const second = (m.inner + 32) / 2;
  const near = (x, y) => Math.abs(x - y) <= 1;
  const allowed = (x) => near(x, 0) || (wide && near(x, second));
  assert.ok(lefts.every(allowed), what + ': left edges ' + JSON.stringify(m.left));
  assert.ok(rights.every(allowed), what + ': right edges ' + JSON.stringify(m.right));
  assert.ok(lefts.some((x) => near(x, 0)), what + ': text starts at the card\'s edge');
  if (wide) assert.ok(lefts.some((x) => near(x, second)), what + ': the second column starts at (inner + 32) / 2');
  assert.deepEqual(m.wrapped, [], what + ': a name or label on two lines');
  assert.equal(m.overflow, false, what + ': sideways scroll');
}

test('the card has one left edge on phones and two on a desktop', async (t) => {
  const states = { fresh, dm, upgrade, listening, opened, everything };
  for (const [width, height] of SIZES) {
    const wide = width >= 900;
    const { page, fx } = await openSetup(t, { status: dm(), viewport: { width, height } });
    for (const [name, make] of Object.entries(states)) {
      fx.status = make();
      await page.reload();
      await filled(page);
      if (name === 'everything') {
        await page.waitForSelector('[data-hear="' + ID.sam + '"]');
        await page.$$eval('#msgCard details', (all) => all.forEach((d) => { d.open = true; }));
      }
      if (name === 'listening') await page.$eval('#msgListenMore', (d) => { d.open = true; });
      edgesOk(await page.evaluate(measureIn, false), wide, name + ' at ' + width + 'x' + height);
    }
    await editor(page, 'msgOpen', ID.ask);
    await page.$eval('#sheetMore', (d) => { d.open = true; });
    const sheet = await page.evaluate(measureIn, true);
    edgesOk(sheet, false, 'the editor at ' + width + 'x' + height);
    // 560 px on a desktop (not the shared dialog's 760), the page less 16 px on each side on a phone
    assert.equal(sheet.width, Math.min(560, width - 32), 'the editor\'s width at ' + width);
    assert.equal(new Set(sheet.actions).size, 1, 'the editor\'s three buttons on one line at ' + width);
    await page.keyboard.press('Escape');
    await sheetClosed(page);
    // names as long as Discord lets them be, and channels her bot does not list: each row and each title on one line
    fx.channels = LONG_CHANNELS;
    fx.status = everything();
    fx.status.discord.listen.places[ID.general] = {};
    await page.reload();
    await filled(page);
    await page.waitForSelector('#msgRules [data-open="' + ID.general + '"]');
    edgesOk(await page.evaluate(measureIn, false), wide, 'long names at ' + width + 'x' + height);
    const cut = await page.$$eval('#msgCard .msg-chan > span', (all) => all.map((node) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return [node.className, node.textContent, range.getBoundingClientRect().width > node.getBoundingClientRect().width + 0.01];   // a hair short is cut too
    }));
    assert.deepEqual(cut.filter(([kind, name, short]) => kind === 'msg-title' && short && name.length < 40).map(([, name]) => name), [],
      'a channel name that fits is whole at ' + width + ' (the server\'s name gives way first)');
    if (!wide) assert.ok(cut.some(([kind, name, short]) => kind === 'msg-where' && short && name.includes('The Very Long Name')), 'the server\'s name is cut at ' + width);
    for (const [list, id] of [['msgOpen', ID.ask], ['msgRules', ID.unknown], ['msgRules', ID.general]]) {
      await editor(page, list, id);
      edgesOk(await page.evaluate(measureIn, true), false, 'the editor of ' + id + ' at ' + width + 'x' + height);
      await page.keyboard.press('Escape');
      await sheetClosed(page);
    }
    fx.channels = CHANNELS;
  }
});

test('the card for direct messages is no taller than before', async (t) => {
  // the card at the top of the stack, before this page (setup_ui.md section 15: base/baseline.json)
  const before = { 1440: 895, 1280: 895, 390: 1449, 375: 1461, 360: 1502 };
  for (const [width, height] of SIZES) {
    const { page, fx } = await openSetup(t, { status: dm(), viewport: { width, height } });
    const dmHeight = (await page.evaluate(measureIn, false)).height;
    fx.status = upgrade();
    await page.reload();
    await filled(page);
    const upgradeHeight = (await page.evaluate(measureIn, false)).height;
    assert.ok(dmHeight <= before[width], 'DM-only at ' + width + ': ' + dmHeight + ' px');
    assert.ok(Math.abs(upgradeHeight - dmHeight) <= 30, 'upgrade at ' + width + ': ' + upgradeHeight + ' px against ' + dmHeight);
  }
});

test('every switch shows a focus mark from the keyboard', async (t) => {
  const { page } = await openSetup(t, { status: everything() });
  const expected = await page.$$eval('#msgCard .switch input', (all) => all.filter((input) => !input.closest('[hidden]') && !input.closest('details:not([open])')).map((input) => input.id));
  await page.$eval('#msgDiscordOn', (input) => input.focus());
  await page.keyboard.press('Shift+Tab');
  const seen = [];
  for (let i = 0; i < 200; i++) {
    await page.keyboard.press('Tab');
    const at = await page.evaluate(() => {
      const node = document.activeElement;
      if (!document.getElementById('msgCard').contains(node)) return { out: true };
      const track = node.matches('.switch input') ? node.nextElementSibling : null;
      return { id: node.id, outline: track ? getComputedStyle(track).outlineStyle : null };
    });
    if (at.out) { if (seen.length) break; continue; }
    if (at.outline !== null) { assert.notEqual(at.outline, 'none', at.id + ' shows where the focus is'); seen.push(at.id); }
  }
  assert.deepEqual(seen, expected);
});

test('the card is the same in simple and professional mode', async (t) => {
  const { page } = await openSetup(t, { status: everything() });
  const visibleControls = () => page.$$eval('#msgCard input, #msgCard select, #msgCard textarea, #msgCard button',
    (all) => all.filter((node) => node.getClientRects().length && !node.closest('[hidden]')).map((node) => node.id || node.textContent));
  const simple = await visibleControls();
  assert.equal(await page.$$eval('#msgCard [data-pro], #msgCard [data-simple]', (all) => all.length), 0);
  await page.click('.oa-mode button[data-mode="pro"]');
  await page.waitForFunction(() => document.documentElement.classList.contains('mode-pro'));
  assert.deepEqual(await visibleControls(), simple);
});

test('forget one person needs the typed word and an id', async (t) => {
  const { page, fx } = await openSetup(t, { status: dm() });
  const disabled = () => page.$eval('#forgetBtn', (node) => node.disabled);
  assert.equal(await disabled(), true);
  await page.fill('#forgetAccount', ID.friend);
  assert.equal(await disabled(), true);
  await page.fill('#forgetConfirm', 'FORGE');
  assert.equal(await disabled(), true);
  await page.fill('#forgetConfirm', 'FORGET');
  assert.equal(await disabled(), false);
  await page.fill('#forgetAccount', 'sam');
  assert.equal(await disabled(), true);
  await page.fill('#forgetAccount', ID.friend);
  fx.onPost['/api/build_f/forget'] = () => ({ json: { ok: true, events: 2, facts: 1, files: 0, query_embeddings: 0, turns: 3, reflection_notes: 0, recalled_in: 0, provider_responses: 1 } });
  await page.click('#forgetBtn');
  await until(() => fx.posts.length === 1, 'the forget request');
  assert.equal(fx.posts[0].url, '/api/build_f/forget');
  assert.deepEqual(fx.posts[0].json, { account: ID.friend, confirmation: 'FORGET' });
  assert.equal(fx.posts[0].headers['x-build-f-action'], 'forget-person');
  await page.waitForFunction(() => document.getElementById('dangerNote').textContent.startsWith('Forgot'));
  assert.equal(await text(page, '#dangerNote'), 'Forgot ' + ID.friend + ': 3 turns, 2 memory events, 1 fact.');
  assert.equal(await page.inputValue('#forgetAccount'), '');
  assert.equal(await page.inputValue('#forgetConfirm'), '');
  assert.equal(await disabled(), true);
  fx.onPost['/api/build_f/forget'] = () => ({ status: 403, json: { detail: 'Forgetting a person works only on the PC OpenAmika runs on.' } });
  await page.fill('#forgetAccount', ID.friend);
  await page.fill('#forgetConfirm', 'FORGET');
  await page.click('#forgetBtn');
  await page.waitForFunction(() => document.getElementById('dangerNote').textContent === 'Forgetting a person works only on the PC OpenAmika runs on.');
});

test('the You & Amika hints stand beside their control on a desktop and under it on a phone', async (t) => {
  // the switch's hint is under it on every width, at the card's left edge: beside it, it began a third left edge
  for (const [width, height] of SIZES) {
    const { page } = await openSetup(t, { status: dm(), viewport: { width, height } });
    await page.waitForFunction(() => !document.getElementById('pRepeat').disabled);
    const boxes = await page.evaluate(() => ['pSilenceNote', 'pRepeatNote', 'pVoiceNote'].map((id) => {
      const hint = document.getElementById(id), row = hint.parentElement.getBoundingClientRect(), r = hint.getBoundingClientRect();
      const control = hint.previousElementSibling.getBoundingClientRect();
      return { id, under: r.top >= control.bottom - 1, share: r.width / row.width, left: r.left - row.left };
    }));
    for (const b of boxes) {
      if (width >= 900 && b.id !== 'pRepeatNote') assert.ok(!b.under, b.id + ' beside its control at ' + width + ': ' + JSON.stringify(b));
      else assert.ok(b.under && b.share > 0.99 && Math.abs(b.left) < 1, b.id + ' under its control, at full width, at ' + width + ': ' + JSON.stringify(b));
    }
  }
});

test('the You & Amika card and the danger zone stack their boxes on every phone', async (t) => {
  // at 390 px two boxes of 150 px fitted side by side, so the phone of 390 read unlike those of 375 and 360: an 18-digit
  // id was cut at its box's edge and the pronunciation label wrapped to five lines
  for (const [width, height] of SIZES.filter(([w]) => w < 900)) {
    const { page } = await openSetup(t, { status: dm(), viewport: { width, height } });
    await page.fill('#forgetAccount', ID.friend);
    const m = await page.evaluate(() => {
      const box = (id) => document.getElementById(id).getBoundingClientRect();
      const account = document.getElementById('forgetAccount'), row = account.closest('.form-row').getBoundingClientRect();
      return { account: box('forgetAccount'), confirm: box('forgetConfirm'), row, fits: account.scrollWidth <= account.clientWidth,
        say: box('pSayAs'), sayRow: document.getElementById('pSayAs').closest('.form-row').getBoundingClientRect(),
        first: box('pVoiceFirst'), sentence: box('pVoiceSentence') };
    });
    const at = ' at ' + width;
    assert.ok(m.confirm.top >= m.account.bottom - 1 && Math.abs(m.account.width - m.row.width) < 1, 'the id box is a row of its own' + at);
    assert.ok(m.fits, 'an 18-digit id is not cut' + at);
    assert.ok(Math.abs(m.say.width - m.sayRow.width) < 1, 'the pronunciation box is full width' + at);
    assert.ok(m.sentence.top >= m.first.bottom - 1, 'the two voice boxes stack' + at);
  }
});

test('the editor of a channel that switched itself off or is paused says so first and never "Ready"', async (t) => {
  const status = opened();
  status.live.discord.blocked = {};
  status.live.discord.paused = { [ID.ask]: '1 of 1 answers this hour' };
  const { page, fx } = await openSetup(t, { status });
  await editor(page, 'msgOpen', ID.comp);
  assert.equal(await text(page, '#sheetReady'), 'Switched itself off: 3 accounts made quiet for held-back answers within 600 s.');
  assert.equal(await page.$eval('#sheetReady', (node) => node.classList.contains('msg-warn')), true);
  assert.equal(await shown(page, '#sheetReopen'), true);
  fx.onPost['/api/build_f/messengers'] = () => {
    const s = copy(status);
    s.live.discord.tripped = {};
    return { json: { ...s, saved: { ...SAVED(), reopened: [ID.comp] } } };
  };
  await page.click('#sheetReopen');
  await until(() => saves(fx).length === 1, 'the act');
  assert.deepEqual(saves(fx)[0].json, { discord: { reopen: [ID.comp] } });
  await toastSays(page, '#companions is switched back on.');
  await page.waitForFunction(() => document.getElementById('sheetReady').textContent.startsWith('Ready:'));
  assert.equal(await shown(page, '#sheetReopen'), false);
  assert.equal(await page.$eval('#msgSheet', (node) => node.open), true, 'the editor stays open');
  await page.keyboard.press('Escape');
  await sheetClosed(page);
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await text(page, '#sheetReady'), 'Paused: 1 of 1 answers this hour.');
  assert.equal(await shown(page, '#sheetReopen'), false);
});

test('the editor says what keeps the check from checking: not saved, cannot be asked, or no answer', async (t) => {
  // the service's reason holds a colon of its own: in the list its cause goes in brackets, and each item is named
  const why = 'her post check cannot be asked: no decision server address is saved';
  for (const [ready, owner, words] of [
    [{ check: false, check_unasked: true, check_problem: why }, ID.me,
      'Not ready: her post check cannot be asked (no decision server address is saved). She stays deaf here until her post check can be asked.'],
    [{ check: false, check_unasked: true, check_problem: why }, '',
      'Not ready: she does not know which account is you and her post check cannot be asked (no decision server address is saved). ' +
      'She stays deaf here until she knows which account is you and her post check can be asked.'],
    [{ check: false, check_unasked: false, check_problem: 'her post check did not answer; the channel opens again within 5 minutes' }, ID.me,
      'Not ready: her post check did not answer. She stays deaf here until her post check answers again.']]) {
    const status = opened();
    status.discord.listen.post_check.advisor = 'decide';
    status.discord.owner_effective = owner;
    status.live.discord.blocked = {};
    Object.assign(status.live.discord.public_ready, ready);
    const { page } = await openSetup(t, { status });
    await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
    await page.selectOption('#msgOpenAdd', ID.help);
    await page.waitForFunction(() => document.getElementById('msgSheet').open);
    assert.equal(await text(page, '#sheetReady'), words);
  }
  const { page } = await openSetup(t, { status: opened() });
  await page.selectOption('#msgCheckBy', 'decide');          // chosen on the card, not saved
  await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  await page.selectOption('#msgOpenAdd', ID.help);
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(page, '#sheetReady'), 'Not ready: the check you chose is not saved yet. She stays deaf here until you save the card.');
});

test('an open channel that only warns is called ready, since strangers are answered there', async (t) => {
  const status = opened();
  status.live.discord.blocked = {};                         // nothing closes #ask-amika
  status.discord.listen.never_say = 0;
  let { page } = await openSetup(t, { status });
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await text(page, '#sheetReady'), 'Ready, but the never-say list is empty.');
  assert.equal(await page.$eval('#sheetReady', (node) => node.classList.contains('msg-warn')), true);
  status.live.discord.listen = 'mention-only: the Message Content Intent is not granted';
  ({ page } = await openSetup(t, { status }));
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await text(page, '#sheetReady'), 'Ready, but the never-say list is empty and Discord has not granted the Message Content Intent.');
  status.discord.owner_effective = '';                      // a blocking item: "Not ready" lists the warnings with it
  ({ page } = await openSetup(t, { status }));
  await editor(page, 'msgOpen', ID.ask);
  assert.equal(await text(page, '#sheetReady'), 'Not ready: she does not know which account is you, the never-say list is empty and ' +
    'Discord has not granted the Message Content Intent. She stays deaf here until she knows which account is you.');
});

test('a channel her bot cannot write in says so in its row, its editor and the state line', async (t) => {
  const status = opened();
  status.live.discord.blocked = {};
  status.live.discord.tripped = {};
  status.discord.listen.places[ID.news] = { hear: 'humans' };
  status.discord.listen.places[ID.chat] = {};                // a channel with rules of its own, on his server
  const { page } = await openSetup(t, { status: copy(status) });
  await page.waitForSelector('#msgOpen [data-id="' + ID.news + '"] .msg-warn');     // once her bot's channels are listed
  const news = await row(page, 'msgOpen', ID.news);
  assert.equal(news.state, 'Her bot cannot write here: give it Send Messages in this channel.');
  assert.equal(await page.$eval('#msgOpen [data-id="' + ID.news + '"] .msg-warn', (node) => node.textContent), news.state);
  assert.equal((await row(page, 'msgRules', ID.chat)).state, '', 'a channel she may write in says nothing');
  assert.equal(await text(page, '#msgDiscordState'), 'Online as @amika. 1 thing below needs a look.');
  assert.equal(await page.$eval('#msgDiscordDot', (node) => node.className), 'dot warn');
  await editor(page, 'msgOpen', ID.news);                    // never "Ready" while she cannot post there
  assert.equal(await text(page, '#sheetReady'), 'Her bot cannot write here: give it Send Messages in this channel.');
  await page.keyboard.press('Escape');
  await sheetClosed(page);
  // a thread is given the thread permission; a new one is asked about before it is opened
  const channels = copy(CHANNELS);
  channels.servers[0].channels[3].can_send = false;          // #ask-amika › help
  const second = await openSetup(t, { status: opened(), channels, confirm: false });
  await second.page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  await second.page.selectOption('#msgOpenAdd', ID.help);
  await second.page.waitForFunction(() => document.getElementById('msgSheet').open);
  assert.equal(await text(second.page, '#sheetReady'), 'Her bot cannot write here: give it Send Messages in Threads.');
  await second.page.click('#msgSheetSave');
  await until(() => second.fx.dialogs.length === 1, 'the question');
  assert.equal(second.fx.dialogs[0], 'Her bot cannot write here. Open #ask-amika › help anyway?');
  assert.equal(second.fx.posts.length, 0);
});

test('a pasted channel id her bot cannot see is not called ready', async (t) => {
  const status = opened();
  status.live.discord.blocked = {};
  const { page, fx } = await openSetup(t, { status, confirm: false });
  await page.waitForFunction(() => document.querySelectorAll('#msgOpenAdd optgroup').length === 2);
  await page.selectOption('#msgOpenAdd', 'paste');
  await page.waitForFunction(() => document.getElementById('msgSheet').open);
  await page.fill('#sheetChannelId', '999999999999999998');
  assert.equal(await text(page, '#sheetReady'), 'Her bot cannot see this channel.');
  await page.fill('#sheetChannelId', ID.help);              // one it can see: the checklist alone
  assert.equal(await text(page, '#sheetReady'), 'Ready: she knows which account is you, her answers are checked and 5 never-say entries are saved.');
  await page.fill('#sheetChannelId', '999999999999999998');
  await page.click('#msgSheetSave');
  await until(() => fx.dialogs.length === 1, 'the question');
  assert.equal(fx.dialogs[0], 'Her bot cannot see this channel. Open Channel 999999999999999998 anyway?');
  assert.equal(fx.posts.length, 0);
});

test('telegram with nobody on its list asks for a look, as discord does', async (t) => {
  const status = everything();
  status.telegram.allowed_users = [];
  const { page } = await openSetup(t, { status });
  assert.equal(await text(page, '#msgTelegramState'), 'Online as @amika_bot. 1 thing below needs a look.');
  assert.equal(await page.$eval('#msgTelegramDot', (node) => node.className), 'dot warn');
  assert.equal(await text(page, '#msgTelegramUsersHint'), 'Nobody is on the list, so she answers no one.');
  await page.fill('#msgTelegramUsers', '123456789');          // typed, not saved: the list is no longer empty
  await page.waitForFunction(() => document.getElementById('msgTelegramState').textContent === 'Online as @amika_bot.');
});

test('a missing discord.py names the python of an install of its own, which the update does not reach', async (t) => {
  const status = dm();
  status.discord_library = false;
  let { page } = await openSetup(t, { status: copy(status) });
  assert.equal(await text(page, '#msgDiscordState'), 'discord.py is missing: stop OpenAmika and run Update_OpenAmika.bat.');
  const python = 'D:\\conda\\envs\\amika-speech\\python.exe';
  Object.assign(status.live.discord, { own_python: true, error: 'discord.py is not installed in the Python that runs this service (' + python +
    '), and Update_OpenAmika.bat installs it into envs\\speech only: run "' + python + '" -m pip install -r messengers\\requirements.txt, then restart OpenAmika' });
  ({ page } = await openSetup(t, { status, viewport: { width: 360, height: 740 } }));
  assert.equal(await text(page, '#msgDiscordState'), status.live.discord.error + '.');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth), false, 'a long path wraps');
});

test('a missing discord.py names the update the service names: ./update_openamika.sh on Linux', async (t) => {
  const status = dm();
  status.discord_library = false;
  status.discord.enabled = false;                        // before "Switched off", as on Windows
  status.live.discord.missing = 'discord.py is missing: stop OpenAmika and run ./update_openamika.sh';
  let { page } = await openSetup(t, { status: copy(status) });
  assert.equal(await text(page, '#msgDiscordState'), 'discord.py is missing: stop OpenAmika and run ./update_openamika.sh.');
  assert.equal(await page.$eval('#msgDiscordDot', (node) => node.className), 'dot err');
  const python = '/home/sam/conda envs/amika/bin/python';
  Object.assign(status.live.discord, { own_python: true, error: 'discord.py is not installed in the Python that runs this service (' + python +
    "), and ./update_openamika.sh installs it into envs/speech only: run '" + python + "' -m pip install -r messengers/requirements.txt, then restart OpenAmika" });
  ({ page } = await openSetup(t, { status }));
  assert.equal(await text(page, '#msgDiscordState'), status.live.discord.error + '.');
});

test('forget one person: a trailing space arms it, nothing kept is said so, and another device cannot use it', async (t) => {
  let { page, fx } = await openSetup(t, { status: dm() });
  await page.fill('#forgetAccount', ID.friend);
  await page.fill('#forgetConfirm', 'FORGET ');               // as the wipe's box, the word is read trimmed
  assert.equal(await page.$eval('#forgetBtn', (node) => node.disabled), false);
  fx.onPost['/api/build_f/forget'] = () => ({ json: { ok: true, events: 0, facts: 0, files: 0, query_embeddings: 0, turns: 0, reflection_notes: 0, recalled_in: 0, provider_responses: 0 } });
  await page.click('#forgetBtn');
  await until(() => fx.posts.length === 1, 'the forget request');
  assert.deepEqual(fx.posts[0].json, { account: ID.friend, confirmation: 'FORGET' });
  await page.waitForFunction(() => document.getElementById('dangerNote').textContent.startsWith('She had'));
  assert.equal(await text(page, '#dangerNote'), 'She had kept nothing from ' + ID.friend + '.');
  assert.equal(await page.isHidden('#forgetElsewhere'), true);
  ({ page, fx } = await openSetup(t, { status: dm(), host: '127.0.0.2', viewport: { width: 360, height: 740 } }));
  assert.deepEqual(await page.evaluate(() => ['forgetAccount', 'forgetConfirm', 'forgetBtn'].map((id) => document.getElementById(id).disabled)), [true, true, true]);
  assert.equal(await text(page, '#forgetElsewhere'), 'Off on this device: open this page on the PC OpenAmika runs on.');
  assert.equal(await page.isVisible('#forgetElsewhere'), true);
  assert.equal(await page.$eval('#wipeConfirm', (node) => node.disabled), false, 'the wipe is the gateway\'s to refuse, as before');
  assert.equal(fx.posts.length, 0);
});

test('who decides and who checks her answers are fields like the "Runs on" box under them', async (t) => {
  for (const [width, height] of [[1280, 900], [360, 740]]) {
    const status = everything();
    const { page } = await openSetup(t, { status, viewport: { width, height } });
    const boxes = await page.evaluate(() => Object.fromEntries(['msgChimeBy', 'msgChimeModel', 'msgCheckBy', 'msgCheckModel'].map((id) => {
      const node = document.getElementById(id), r = node.getBoundingClientRect(), field = node.closest('.field').getBoundingClientRect();
      const label = node.closest('.field').querySelector(':scope > label');
      return [id, { left: r.left, fieldLeft: field.left, right: r.right, fieldRight: field.right, label: label && label.textContent,
        caps: label && getComputedStyle(label).textTransform }];
    })));
    for (const [by, model] of [['msgChimeBy', 'msgChimeModel'], ['msgCheckBy', 'msgCheckModel']]) {
      const at = ' at ' + width;
      assert.equal(boxes[by].left, boxes[model].left, by + ' starts where "Runs on" starts' + at);
      assert.equal(boxes[by].left, boxes[by].fieldLeft, by + ' at its field\'s edge' + at);
      assert.equal(boxes[by].right, boxes[by].fieldRight, by + ' as wide as its field' + at);
      assert.equal(boxes[by].caps, boxes[model].caps, 'one label style' + at);
    }
    assert.deepEqual([boxes.msgChimeBy.label, boxes.msgCheckBy.label], ['Who decides', 'Who checks her answers']);
  }
});

test('the editor scrolls its rules and keeps its buttons below them, in the style of each other', async (t) => {
  for (const [width, height] of SIZES) {
    const { page } = await openSetup(t, { status: opened(), viewport: { width, height } });
    await editor(page, 'msgOpen', ID.ask);
    await page.$eval('#sheetMore', (d) => { d.open = true; });
    await page.$eval('#msgSheetBody', (b) => { b.scrollTop = b.scrollHeight; });
    const m = await page.evaluate(() => {
      const body = document.getElementById('msgSheetBody'), bar = document.querySelector('#msgSheet .oa-consent-actions');
      const style = (id) => { const cs = getComputedStyle(document.getElementById(id)); return [cs.textTransform, cs.fontSize]; };
      return { body: body.getBoundingClientRect(), bar: bar.getBoundingClientRect(), dialog: document.getElementById('msgSheet').getBoundingClientRect(),
        scrolls: body.scrollHeight > body.clientHeight, position: getComputedStyle(bar).position,
        styles: ['msgSheetRemove', 'msgSheetCancel', 'msgSheetSave'].map(style) };
    });
    const at = ' at ' + width + 'x' + height;
    assert.equal(m.position, 'static', 'nothing lies over the rules' + at);
    assert.ok(m.bar.top >= m.body.bottom - 0.5, 'the buttons are below the rules' + at);
    assert.ok(m.bar.bottom <= m.dialog.bottom + 0.5, 'and inside the editor' + at);
    assert.ok(m.scrolls, 'the rules scroll' + at);
    assert.equal(new Set(m.styles.map(String)).size, 1, 'Remove, Cancel and Save look alike' + at + ': ' + JSON.stringify(m.styles));
  }
});

test('the saved token hint shows its characters as they are, and the boxes grow with their lines', async (t) => {
  const { page } = await openSetup(t, { status: everything() });
  assert.equal(await text(page, '#msgTelegramHint'), '(saved …9f3a)');
  assert.equal(await page.$eval('#msgTelegramHint', (node) => getComputedStyle(node).textTransform), 'none');
  assert.equal(await page.$eval('#msgDiscordNames', (node) => node.rows), 2);
  await page.fill('#msgDiscordNames', 'Amika\nAmi\nMika\nAmi-chan');
  const names = await page.$eval('#msgDiscordNames', (node) => [node.rows, node.scrollHeight <= node.clientHeight]);
  assert.deepEqual(names, [4, true], 'four names, four rows, nothing hidden');
  await page.fill('#msgDiscordNames', Array.from({ length: 12 }, (_, n) => 'name' + n).join('\n'));
  assert.equal(await page.$eval('#msgDiscordNames', (node) => node.rows), 8, 'at most 8 rows, then it scrolls');
  // the never-say box shows example names only while nothing is saved
  assert.equal(await page.getAttribute('#msgNeverSay', 'placeholder'), 'Type more, one per line');
  const none = await openSetup(t, { status: dm() });
  assert.equal(await none.page.getAttribute('#msgNeverSay', 'placeholder'), 'Sam Example\nSpringfield\nExample Street');
});

test('a channel of his own shows its joining numbers only where she joins in', async (t) => {
  const { page } = await openSetup(t, { status: opened() });       // listening on, joining in off on the card
  const numbers = () => page.$eval('#sheetEagerness', (node) => !node.closest('.msg-item').hidden);
  await editor(page, 'msgRules', ID.unknown);
  await page.$eval('#sheetMore', (d) => { d.open = true; });
  assert.equal(await page.inputValue('#sheetJoin'), '');
  assert.equal(await numbers(), false, '"As everywhere" while she joins in nowhere');
  await page.selectOption('#sheetJoin', 'yes');
  assert.equal(await numbers(), true);
  await page.selectOption('#sheetJoin', 'no');
  assert.equal(await numbers(), false);
  await page.keyboard.press('Escape');
  await sheetClosed(page);
  await flip(page, 'msgChimeOn');                                   // on in the card, not saved
  await editor(page, 'msgRules', ID.unknown);
  assert.equal(await numbers(), true, '"As everywhere" while she joins in everywhere');
});

test('while the service is not answering nothing can be sent, and the note says why', async (t) => {
  const { page, fx } = await openSetup(t, { status: opened(), clock: true });
  await page.fill('#msgDiscordNames', 'Amika\nKiri');
  fx.down = true;
  await page.clock.fastForward(10000);
  await page.waitForFunction(() => !document.getElementById('msgAlert').hidden);
  assert.equal(await text(page, '#msgNote'), 'Not saved: the messengers service is not answering.');
  assert.deepEqual(await page.$$eval('#msgSave, #msgReconnect, [data-reopen]', (all) => all.map((b) => b.disabled)), [true, true, true]);
  fx.down = false;
  await page.clock.fastForward(10000);
  await page.waitForFunction(() => document.getElementById('msgAlert').hidden);
  assert.equal(await page.$eval('#msgSave', (node) => node.disabled), false);
  assert.equal(await text(page, '#msgNote'), 'Not saved yet. Saving reconnects her Discord bot.');
});

test('skip what she just said saves on change', async (t) => {
  let { page, fx } = await openSetup(t, { status: dm() });
  await page.waitForFunction(() => !document.getElementById('pRepeat').disabled);
  assert.equal(await checked(page, 'pRepeat'), true);
  // what "off" does, as her brain and voice have it: main's own rule, an exact echo of her quick line, still holds
  assert.equal(await page.$eval('#pRepeatNote', (node) => node.textContent), 'She leaves out a line that only repeats '
    + 'what she said a moment ago. Off: only her quick line said again word for word is left out, as before.');
  fx.onPost['/api/build_f/conversation'] = (json) => ({ json: { ...CONVERSATION, repeat_filter: json.repeat_filter } });
  await flip(page, 'pRepeat');
  await until(() => fx.posts.length === 1, 'the change');
  assert.deepEqual(fx.posts[0].json, { repeat_filter: false });
  assert.equal(fx.posts[0].headers['x-build-f-action'], 'conversation');
  await toastSays(page, 'Saved — applies from her next reply.');
  assert.equal(await checked(page, 'pRepeat'), false);
  fx.onPost['/api/build_f/conversation'] = () => ({ status: 400, json: { detail: 'repeat_filter must be true or false.' } });
  await flip(page, 'pRepeat');
  await toastSays(page, 'repeat_filter must be true or false.');
  assert.equal(await checked(page, 'pRepeat'), false, 'a refusal flips it back');
  // a brain that does not say which it is: the switch stays out of reach
  const older = { ...CONVERSATION };
  delete older.repeat_filter;
  ({ page, fx } = await openSetup(t, { status: dm(), conversation: older }));
  await page.waitForFunction(() => document.getElementById('pSilenceNote').textContent.startsWith('After about'));
  assert.equal(await page.$eval('#pRepeat', (node) => node.disabled), true);
});
