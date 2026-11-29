'use strict';

const $ = id => document.getElementById(id);
const picture = $('picture');
const soundStatus = $('dialogue-status');
let state = null;
let clock = null;
let paused = false;
let frameNumber = 0;
let pictureUrl = null;
let pictureEpoch = 0;
let viewerEpoch = 0;
let asking = false;
let microphonePending = false;
let recorder = null;
let playback = null;
let workerReady = null;
let lastAnswer = '';

async function request(path, init = {}) {
  const response = await fetch(path, { cache: 'no-store', ...init });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(typeof body.detail === 'string' ? body.detail : '连接暂不可用');
    error.status = response.status;
    throw error;
  }
  return response;
}

const post = (path, value = {}) => request(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(value),
});

function updateClock() {
  $('uptime').hidden = !clock;
  if (!clock) return;
  const seconds = Math.max(0, Math.floor(clock.seconds + (performance.now() - clock.at) / 1000));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  $('uptime').textContent = '已运行 ' + (hours ? hours + ' 小时 ' : '')
    + (hours || minutes ? minutes + ' 分 ' : '') + (seconds % 60) + ' 秒';
}

function clearPicture() {
  pictureEpoch++;
  frameNumber = 0;
  picture.hidden = true;
  picture.removeAttribute('src');
  if (pictureUrl) URL.revokeObjectURL(pictureUrl);
  pictureUrl = null;
  $('latency').hidden = true;
  $('no-picture').hidden = false;
}

function connectionStatus(text, caution) {
  $('camera-status').textContent = text;
  $('camera-status').classList.toggle('offline', caution);
}

function showLogin() {
  viewerEpoch++;
  state = null;
  clock = null;
  paused = false;
  if (recorder) recorder.stop(true);
  stopSpeech();
  clearPicture();
  lastAnswer = '';
  $('answer').textContent = '';
  $('answer').hidden = true;
  $('question').value = '';
  soundStatus.textContent = '';
  $('login').hidden = false;
  $('dashboard').hidden = true;
  $('logout').hidden = true;
  $('pause').setAttribute('aria-pressed', 'false');
  $('pause').textContent = '暂停';
  updateClock();
}

function renderActions() {
  const enabled = !!(state?.vision && state.frame && !paused);
  $('send').disabled = !enabled || asking;
  $('question').disabled = !enabled || asking;
  $('mic').hidden = !state?.asr || !state?.vision || !navigator.mediaDevices || !window.MediaRecorder;
  $('mic').disabled = !enabled || asking || microphonePending || !!playback;
  $('speak').hidden = !state?.speech || !lastAnswer || !!playback;
  $('speak').disabled = !!recorder;
  $('interrupt').hidden = !playback;
}

function renderAlerts(alerts) {
  const states = {
    pending: '正在尝试发送', local: '已记入看护页', accepted: '服务已接受',
    partial: '部分被接受', failed: '发送失败', no_devices: '还没有设备订阅', interrupted: '发送中断',
  };
  $('alert-list').replaceChildren(...alerts.slice(0, 4).map(row => {
    const item = document.createElement('li');
    const time = document.createElement('time');
    const sent = new Date(row.created * 1000);
    time.dateTime = sent.toISOString();
    time.textContent = sent.toLocaleTimeString();
    const receipt = row.accepted || row.failed ? `（接受 ${row.accepted}，失败 ${row.failed}）` : '';
    item.append('手动测试 · ' + (states[row.state] ?? row.state) + receipt, time);
    return item;
  }));
}

function getWorker() {
  if (!workerReady) {
    workerReady = navigator.serviceWorker.register('/sw.js')
      .then(() => navigator.serviceWorker.ready)
      .catch(() => {
        workerReady = null;
        throw new Error('系统通知组件启动失败');
      });
  }
  return workerReady;
}

function renderState(value, synchronize = true) {
  state = value;
  if (synchronize) clock = { seconds: value.uptime_seconds, at: performance.now() };
  $('login').hidden = true;
  $('dashboard').hidden = false;
  $('logout').hidden = false;
  updateClock();
  $('vision-state').textContent = value.vision ? '本地模型' : '待接入';
  $('dialogue-help').textContent = value.vision
    ? '问题会连同最新取样画面交给本地模型。'
    : '接入本地视觉模型后，可用正在更新的画面提问。';
  $('observation').textContent = paused ? '本页预览已暂停。' : !value.auto_observe
    ? '未开启自动观察。' : value.observation || '等待模型对新画面的观察。';
  const supportsPush = !!(value.push_key && window.PushManager && window.Notification && navigator.serviceWorker);
  $('push-state').textContent = value.subscribed ? '已订阅' : '页内';
  $('subscribe').hidden = !supportsPush;
  $('subscribe').textContent = value.subscribed ? '停用系统通知' : '开启系统通知';
  $('push-info').textContent = value.push_key
    ? '请在主屏幕 Web App 中授权。服务接受只是投递回执。'
    : '测试提醒会留在本页，可在设置中接入 Apple 系统通知。';
  if (supportsPush) getWorker().catch(() => {});
  renderAlerts(value.alerts);
  renderActions();
}

async function updateState() {
  const epoch = viewerEpoch;
  try {
    const response = await request('/api/state', { signal: AbortSignal.timeout?.(2500) });
    const value = await response.json();
    if (epoch === viewerEpoch) renderState(value);
  } catch (error) {
    if (epoch !== viewerEpoch) return;
    if (error.status === 401) {
      if ($('login').hidden || state) showLogin();
    } else {
      clock = null;
      connectionStatus('连接中断', true);
      clearPicture();
      $('no-picture').textContent = '连接中断，等待恢复';
      if (!state) {
        $('login').hidden = false;
        $('login-info').textContent = '暂时连不到服务。';
      } else {
        state.frame = null;
        renderActions();
      }
    }
  }
}

async function updateFrame() {
  if (!state || paused || document.hidden) return;
  const epoch = pictureEpoch;
  let nextUrl = null;
  try {
    const start = performance.now();
    const response = await request('/api/frame?after=' + frameNumber, { signal: AbortSignal.timeout?.(2200) });
    if (epoch !== pictureEpoch || paused) return;
    if (response.status === 204) return;
    const serverAge = Number(response.headers.get('X-Frame-Age-Ms'));
    const next = Number(response.headers.get('X-Frame-Id'));
    const image = new Image();
    nextUrl = URL.createObjectURL(await response.blob());
    image.src = nextUrl;
    await image.decode();
    if (epoch !== pictureEpoch || paused || document.hidden) return;
    const elapsed = Math.round(performance.now() - start);
    picture.src = nextUrl;
    if (pictureUrl) URL.revokeObjectURL(pictureUrl);
    pictureUrl = nextUrl;
    nextUrl = null;
    frameNumber = next;
    picture.hidden = false;
    $('no-picture').hidden = true;
    $('latency').value = '预览刷新 ' + elapsed + ' ms';
    $('latency').title = '本次请求到 JPEG 解码 ' + elapsed + ' ms，服务器发出时这帧已接收 ' + serverAge + ' ms。';
    $('latency').hidden = false;
    connectionStatus(state.camera === 'demo' ? '合成演示' : '局域网 RTSP', false);
  } catch (error) {
    if (epoch !== pictureEpoch) return;
    if (error.status === 401) return showLogin();
    clearPicture();
    connectionStatus(state?.camera === 'demo' ? '等待演示' : '等待摄像头', true);
    $('no-picture').textContent = '暂无新画面';
  } finally {
    if (nextUrl) URL.revokeObjectURL(nextUrl);
  }
}

$('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  const code = $('code').value.trim();
  $('code').value = '';
  $('login-info').textContent = '';
  try {
    await post('/api/login', { code });
    await updateState();
  } catch (error) {
    $('login-info').textContent = error.message;
  }
});

$('logout').addEventListener('click', async () => {
  try {
    await post('/api/logout');
    showLogin();
  } catch (error) {
    if (error.status === 401) showLogin();
    else soundStatus.textContent = error.message;
  }
});

$('pause').addEventListener('click', () => {
  paused = !paused;
  clearPicture();
  $('pause').setAttribute('aria-pressed', String(paused));
  $('pause').textContent = paused ? '继续' : '暂停';
  $('no-picture').textContent = paused ? '本页预览已暂停' : '等待新画面';
  connectionStatus(paused ? '本页暂停' : '连接中', true);
  if (paused && recorder) recorder.stop(true);
  if (state) renderState(state, false);
});

if (document.fullscreenEnabled && $('screen').requestFullscreen) {
  $('fullscreen').hidden = false;
  $('fullscreen').addEventListener('click', async () => {
    try { await $('screen').requestFullscreen(); }
    catch { connectionStatus('全屏不可用', true); }
  });
}

async function ask(text) {
  if (!text.trim() || asking) return;
  if (!state?.frame || paused) {
    soundStatus.textContent = '等新画面出现后再提问。';
    return;
  }
  asking = true;
  const epoch = viewerEpoch;
  lastAnswer = '';
  $('answer').hidden = true;
  soundStatus.textContent = '本地模型正在回答…';
  renderActions();
  try {
    const response = await post('/api/ask', { text });
    const answer = await response.json();
    if (!state || epoch !== viewerEpoch) return;
    lastAnswer = answer.text;
    $('answer').textContent = answer.text;
    $('answer').hidden = false;
    soundStatus.textContent = '基于提问时的取样画面。';
  } catch (error) {
    if (epoch === viewerEpoch) soundStatus.textContent = error.message;
  } finally {
    asking = false;
    renderActions();
  }
}

$('question-form').addEventListener('submit', event => {
  event.preventDefault();
  if (recorder) recorder.stop(true);
  void ask($('question').value);
});

$('mic').addEventListener('click', async () => {
  if (recorder) return recorder.stop(false);
  const epoch = viewerEpoch;
  microphonePending = true;
  renderActions();
  let device;
  try {
    device = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!state || epoch !== viewerEpoch || paused || document.hidden || asking || playback) {
      device.getTracks().forEach(track => track.stop());
      return;
    }
    const media = new MediaRecorder(device);
    const pieces = [];
    let cancelled = false;
    let timer;
    recorder = {
      stop(discard) {
        cancelled ||= discard;
        clearTimeout(timer);
        if (media.state !== 'inactive') media.stop();
        device.getTracks().forEach(track => track.stop());
      },
    };
    media.ondataavailable = event => { if (!cancelled && event.data.size) pieces.push(event.data); };
    media.onerror = () => {
      recorder?.stop(true);
      soundStatus.textContent = '麦克风录制中断。';
    };
    media.onstop = async () => {
      recorder = null;
      $('mic').setAttribute('aria-pressed', 'false');
      $('mic').textContent = '录音提问';
      try {
        if (!cancelled && state && epoch === viewerEpoch) {
          soundStatus.textContent = '本地听写中…';
          const response = await request('/api/transcribe', {
            method: 'POST',
            body: new Blob(pieces, { type: media.mimeType }),
          });
          const { text } = await response.json();
          if (state && epoch === viewerEpoch && text) {
            $('question').value = text;
            soundStatus.textContent = '请确认听写内容，再发送问题。';
          } else if (state && epoch === viewerEpoch) {
            soundStatus.textContent = '没有听清，请重录。';
          }
        }
      } catch (error) {
        if (epoch === viewerEpoch) soundStatus.textContent = error.message;
      } finally {
        renderActions();
      }
    };
    media.start();
    timer = setTimeout(() => recorder?.stop(false), 8000);
    $('mic').textContent = '结束录音';
    $('mic').setAttribute('aria-pressed', 'true');
    soundStatus.textContent = '正在录音，最长 8 秒。';
  } catch {
    device?.getTracks().forEach(track => track.stop());
    recorder = null;
    soundStatus.textContent = '麦克风不可用，请检查浏览器权限。';
  } finally {
    microphonePending = false;
    renderActions();
  }
});

function stopSpeech() {
  if (!playback) return;
  const session = playback;
  playback = null;
  session.abort.abort();
  clearTimeout(session.timer);
  void session.context.close().catch(() => {});
  renderActions();
}

$('interrupt').addEventListener('click', () => {
  stopSpeech();
  soundStatus.textContent = '已停止播放。';
});

$('speak').addEventListener('click', async () => {
  const Audio = window.AudioContext || window.webkitAudioContext;
  if (!Audio || !lastAnswer || playback) return;
  const session = { context: new Audio(), abort: new AbortController() };
  playback = session;
  renderActions();
  try {
    const { context, abort } = session;
    await context.resume();
    const response = await request('/api/speak', {
      method: 'POST', signal: abort.signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: lastAnswer }),
    });
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let tail = '';
    let nextTime = context.currentTime;
    let done = false;
    let played = false;
    soundStatus.textContent = '本地语音合成中…';
    while (!done) {
      const chunk = await reader.read();
      if (chunk.done) break;
      tail += decoder.decode(chunk.value, { stream: true });
      const lines = tail.split('\n');
      tail = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.error) throw new Error('本地语音服务暂不可用。');
        if (event.done) { done = true; break; }
        const binary = atob(event.pcm);
        if (!binary.length || binary.length % 2) throw new Error('音频格式不正确。');
        const buffer = context.createBuffer(1, binary.length / 2, 24000);
        const channel = buffer.getChannelData(0);
        for (let i = 0; i < channel.length; i++) {
          const sample = binary.charCodeAt(i * 2) | (binary.charCodeAt(i * 2 + 1) << 8);
          channel[i] = (sample >= 32768 ? sample - 65536 : sample) / 32768;
        }
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(context.destination);
        nextTime = Math.max(nextTime, context.currentTime + 0.04);
        source.start(nextTime);
        nextTime += buffer.duration;
        played = true;
        soundStatus.textContent = '正在播放…';
      }
    }
    if (!done || !played) throw new Error('没有收到完整音频。');
    await reader.cancel();
    session.timer = setTimeout(() => {
      if (playback === session) {
        stopSpeech();
        soundStatus.textContent = '播放结束。';
      }
    }, Math.max(0, (nextTime - context.currentTime) * 1000));
  } catch (error) {
    if (playback === session) {
      stopSpeech();
      soundStatus.textContent = error.message;
    }
  }
});

const notice = $('notification-status');
$('notify').addEventListener('click', async () => {
  try {
    await post('/api/test-notification');
    notice.textContent = state?.push_key ? '已提交手动测试，请看下方回执。' : '已生成一条页内测试提醒。';
    await updateState();
  } catch (error) {
    notice.textContent = error.message;
  }
});

$('subscribe').addEventListener('click', async () => {
  $('subscribe').disabled = true;
  try {
    if (state.subscribed) {
      const worker = await getWorker();
      const current = await worker.pushManager.getSubscription();
      await request('/api/push', { method: 'DELETE' });
      if (current) await current.unsubscribe();
    } else {
      if (await Notification.requestPermission() !== 'granted') {
        throw new Error('未获得系统通知权限，请检查系统设置。');
      }
      const worker = await getWorker();
      const encoded = state.push_key.replace(/-/g, '+').replace(/_/g, '/');
      const key = Uint8Array.from(atob(encoded.padEnd(Math.ceil(encoded.length / 4) * 4, '=')), c => c.charCodeAt(0));
      const subscription = await worker.pushManager.getSubscription()
        || await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      const { endpoint, keys } = subscription.toJSON();
      await post('/api/push', { endpoint, keys });
    }
    await updateState();
    notice.textContent = '';
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    $('subscribe').disabled = false;
  }
});

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    clearPicture();
    if (recorder) recorder.stop(true);
    stopSpeech();
  }
});

async function pollState() {
  if (!document.hidden) await updateState();
  setTimeout(pollState, 1500);
}

async function pollFrame() {
  await updateFrame();
  setTimeout(pollFrame, 480);
}

setInterval(updateClock, 300);
void pollState();
void pollFrame();
