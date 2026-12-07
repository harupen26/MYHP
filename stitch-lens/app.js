const $ = (id) => document.getElementById(id);
const state = { result: null, original: null, method: 'nearest_length', view: 'original', stream: null, busy: false, lastOpenedUrl: null };
const allowed = ['image/png', 'image/jpeg', 'image/webp'];
const decoderWorker = new Worker('./decoder-worker.js', { type: 'module' });
const pendingDecodes = new Map();
let nextDecodeId = 0;
decoderWorker.onmessage = ({ data }) => {
  if (data.type === 'status' || data.type === 'ready') {
    $('engine-status').textContent = data.type === 'ready' ? 'Decoder ready on this device' : data.message;
    return;
  }
  const pending = pendingDecodes.get(data.id);
  if (!pending) return;
  pendingDecodes.delete(data.id);
  if (data.type === 'error') pending.reject(new Error(data.message));
  else pending.resolve(data);
};
decoderWorker.onerror = () => {
  $('engine-status').textContent = 'Could not load the on-device decoder';
  for (const pending of pendingDecodes.values()) pending.reject(new Error('Could not load the decoder. Check your internet connection and reload.'));
  pendingDecodes.clear();
};
decoderWorker.postMessage({ type: 'init' });

async function prepareImage(file, fullResolution) {
  if (fullResolution) return { image: await file.arrayBuffer(), mime: file.type };
  const url = URL.createObjectURL(file);
  try {
    const picture = new Image();
    picture.src = url;
    await picture.decode();
    if (Math.max(picture.naturalWidth, picture.naturalHeight) <= 1400) {
      return { image: await file.arrayBuffer(), mime: file.type };
    }
    const ratio = 1400 / Math.max(picture.naturalWidth, picture.naturalHeight);
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(picture.naturalWidth * ratio);
    canvas.height = Math.round(picture.naturalHeight * ratio);
    canvas.getContext('2d').drawImage(picture, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!blob) throw new Error('Could not prepare the photo.');
    return { image: await blob.arrayBuffer(), mime: 'image/png' };
  } finally { URL.revokeObjectURL(url); }
}
function decodeOnDevice(image, mime, bitCount) {
  const id = ++nextDecodeId;
  return new Promise((resolve, reject) => {
    pendingDecodes.set(id, { resolve, reject });
    decoderWorker.postMessage({ type: 'decode', id, image, mime, bitCount }, [image]);
  });
}
function releaseResultImages() {
  for (const url of Object.values(state.result?.images || {})) URL.revokeObjectURL(url);
}
const destinations = {
  123: { url: 'https://harupen.com/', label: 'harupen.com' },
  DATA: { url: 'https://scf.acm.org/2026/', label: 'SCF 2026' },
};

function reserveTab() {
  // Reserve the new tab during the photo/capture gesture: Safari may block
  // window.open after the asynchronous upload and image processing finish.
  try {
    const tab = window.open('about:blank', '_blank');
    if (tab) {
      tab.document.title = 'Reading Stitch Barcode';
      tab.document.body.textContent = 'Reading the stitched barcode...';
    }
    return tab;
  } catch { return null; }
}
function closeTab(tab) {
  try { if (tab && !tab.closed) tab.close(); } catch { /* Browser controls tabs. */ }
}
function decodedText(bits) {
  try {
    const bytes = bits.match(/.{8}/g).map((byte) => parseInt(byte, 2));
    const text = new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(bytes));
    return [...text].every((character) => character.codePointAt(0) >= 32) ? text : null;
  } catch { return null; }
}
function destinationFor(method, bitCount) {
  if (!method || method.valid_packet_count < 1) return null;
  if (bitCount === 8 && method.consensus_binary?.length === 8 && method.consensus_decimal === 123) return destinations[123];
  if (bitCount === 32 && method.consensus_binary?.length === 32 && decodedText(method.consensus_binary) === 'DATA') return destinations.DATA;
  return null;
}
function openDestination(destination, reservedTab) {
  const panel = $('destination');
  panel.hidden = !destination;
  if (!destination) { closeTab(reservedTab); return; }
  const link = $('destination-link');
  link.href = destination.url;
  link.textContent = `Open ${destination.label} in a new tab`;
  if (state.lastOpenedUrl === destination.url) {
    closeTab(reservedTab);
    $('destination-hint').textContent = 'Already opened in a new tab. Return here to inspect the stitch and HSV images.';
    return;
  }
  let opened = false;
  try {
    const tab = reservedTab && !reservedTab.closed ? reservedTab : window.open(destination.url, '_blank');
    if (tab) {
      tab.opener = null;
      if (tab === reservedTab) tab.location.replace(destination.url);
      opened = true;
    }
  } catch { /* The link remains available if popups are blocked. */ }
  if (opened) state.lastOpenedUrl = destination.url;
  $('destination-hint').textContent = opened
    ? 'Opened in a new tab. Return here to inspect the stitch and HSV images.'
    : 'If the new tab did not open, tap the link above.';
}

function setStatus(label, className) {
  const badge = $('result-badge');
  badge.textContent = label;
  badge.className = `result-badge ${className}`;
}
function showError(message) {
  $('error').textContent = message;
  $('error').hidden = false;
  $('loading').hidden = true;
  setStatus('NEEDS ATTENTION', 'error-badge');
}
function stopCamera() {
  if (state.stream) state.stream.getTracks().forEach((track) => track.stop());
  state.stream = null;
  $('camera').srcObject = null;
  $('camera').hidden = true;
  $('capture-btn').hidden = true;
  $('camera-btn-label').textContent = 'Use camera';
}
async function openCamera() {
  if (state.stream) { stopCamera(); renderView(); return; }
  if (!navigator.mediaDevices?.getUserMedia) {
    // HTTP on a second device is not a secure context for getUserMedia.
    // HTML Media Capture still lets iPad Safari take a photo and upload it.
    $('camera-input').click();
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false });
    state.stream = stream;
    $('camera').srcObject = stream;
    $('camera').hidden = false;
    $('preview').hidden = true;
    $('empty-state').hidden = true;
    $('view-chip').hidden = false;
    $('view-chip-text').textContent = 'Live camera';
    $('camera-btn-label').textContent = 'Close camera';
    $('capture-btn').hidden = false;
    $('error').hidden = true;
    await $('camera').play();
  } catch (error) {
    stopCamera();
    showError('Could not open the camera. Check browser permissions or upload a photo instead.');
  }
}
async function capture() {
  const video = $('camera');
  if (!video.videoWidth || !video.videoHeight) return showError('Camera is still starting. Try again in a moment.');
  const canvas = document.createElement('canvas');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext('2d').drawImage(video, 0, 0);
  const reservedTab = reserveTab();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .95));
  stopCamera();
  if (blob) decodeImage(blob, 'Camera capture.jpg', reservedTab);
  else closeTab(reservedTab);
}
async function decodeImage(file, label, existingTab) {
  if (state.busy) { closeTab(existingTab); return; }
  const reservedTab = existingTab === undefined ? reserveTab() : existingTab;
  if (!allowed.includes(file.type)) {
    if (!file.type.startsWith('image/')) { closeTab(reservedTab); return showError('Choose an image to decode.'); }
    try {
      const url = URL.createObjectURL(file);
      try {
        const picture = new Image();
        picture.src = url;
        await picture.decode();
        const canvas = document.createElement('canvas');
        canvas.width = picture.naturalWidth;
        canvas.height = picture.naturalHeight;
        canvas.getContext('2d').drawImage(picture, 0, 0);
        const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .92));
        if (!jpeg) throw new Error('Unable to convert the photo.');
        return decodeImage(jpeg, label, reservedTab);
      } finally { URL.revokeObjectURL(url); }
    } catch { closeTab(reservedTab); return showError('This photo format could not be read. Try taking a new photo or use JPEG.'); }
  }
  if (file.size > 16 * 1024 * 1024) { closeTab(reservedTab); return showError('The image must be smaller than 16 MB.'); }
  stopCamera();
  if (state.original) URL.revokeObjectURL(state.original);
  state.original = URL.createObjectURL(file);
  state.currentFile = file;
  state.currentLabel = label;
  releaseResultImages();
  state.result = null;
  state.lastOpenedUrl = null;
  state.view = 'original';
  $('image-label').textContent = label;
  $('error').hidden = true;
  $('result-empty').hidden = false;
  $('result-content').hidden = true;
  $('empty-state').hidden = true;
  state.busy = true;
  $('upload-btn').disabled = true;
  $('capture-btn').disabled = true;
  renderView();
  $('loading').hidden = false;
  const loadingTitle = $('loading').querySelector('strong');
  const startedAt = Date.now();
  const timer = setInterval(() => {
    loadingTitle.textContent = `Reading the stitches… ${Math.floor((Date.now() - startedAt) / 1000)}s`;
  }, 1000);
  setStatus('ANALYZING', 'idle');
  try {
    const { image, mime } = await prepareImage(file, $('full-resolution').checked);
    const payload = await decodeOnDevice(image, mime, Number($('bit-count').value));
    payload.images = Object.fromEntries(Object.entries(payload.images).map(([name, bytes]) =>
      [name, URL.createObjectURL(new Blob([bytes], { type: 'image/png' }))]));
    state.result = payload;
    state.view = 'path';
    renderResult();
    openDestination(destinationFor(payload.summary.methods[state.method], payload.bit_count), reservedTab);
  } catch (error) {
    closeTab(reservedTab);
    showError(error.message || 'Could not decode the image.');
  } finally {
    clearInterval(timer);
    loadingTitle.textContent = 'Reading the stitches…';
    $('loading').hidden = true;
    state.busy = false;
    $('upload-btn').disabled = false;
    $('capture-btn').disabled = false;
    renderView();
  }
}
function viewUrl() {
  if (!state.result || state.view === 'original') return state.original;
  const names = {
    mask: '01_hsv_mask.png',
    stitches: `02_${state.method}_all_stitches_0_1_M.png`,
    path: `03_${state.method}_traversal_decode.png`,
  };
  return state.result.images[names[state.view]] || state.original;
}
function renderView() {
  if (state.stream) return;
  const url = viewUrl();
  const preview = $('preview');
  preview.hidden = !url;
  if (url && preview.src !== new URL(url, location.href).href) preview.src = url;
  $('empty-state').hidden = !!url;
  $('view-chip').hidden = !url;
  $('view-chip-text').textContent = {
    original: 'Original image', mask: 'HSV color mask', stitches: 'Detected stitches', path: 'Decoded traversal'
  }[state.view];
  document.querySelectorAll('.tab').forEach((tab) => {
    const selected = tab.dataset.view === state.view;
    tab.classList.toggle('active', selected);
    tab.setAttribute('aria-selected', String(selected));
  });
}
function renderResult() {
  if (!state.result) return;
  const { summary } = state.result;
  const method = summary.methods[state.method];
  const bits = method?.consensus_binary;
  const hasResult = bits != null && method.consensus_decimal != null && method.valid_packet_count > 0;
  $('result-empty').hidden = true;
  $('result-content').hidden = false;
  $('decimal').textContent = hasResult ? method.consensus_decimal : '—';
  $('binary').textContent = hasResult ? bits.match(/.{1,8}/g).join(' ') : 'No valid packet';
  const byteResult = $('byte-result');
  const showBytes = hasResult && state.result.bit_count === 32;
  byteResult.hidden = !showBytes;
  if (showBytes) {
    const values = bits.match(/.{8}/g).map((byte) => parseInt(byte, 2));
    $('byte-values').textContent = values.join(' · ');
    try {
      $('utf8-text').textContent = decodedText(bits) ?? 'Invalid or non-printable UTF-8';
    } catch { $('utf8-text').textContent = 'Invalid UTF-8'; }
  }
  $('copy-btn').hidden = !hasResult;
  const message = $('message');
  message.classList.toggle('warn', !hasResult);
  if (hasResult && state.result.bit_count === 32 && !decodedText(bits)) {
    setStatus('REVIEW RESULT', 'warning');
    message.textContent = `Parity passed, but the bytes are not readable UTF-8. Check the stitch path. Analysis: ${state.result.processing_seconds}s.`;
  } else if (hasResult) {
    setStatus('DECODED', 'success');
    message.textContent = `A valid packet was found in the stitched pattern. Analysis: ${state.result.processing_seconds}s.`;
  } else {
    setStatus('NO VALID PACKET', 'warning');
    message.textContent = method?.decode_error || 'Stitches were detected, but no valid data packet was found. Try a clearer, closer photo.';
  }
  document.querySelectorAll('[data-method]').forEach((button) => {
    const selected = button.dataset.method === state.method;
    button.classList.toggle('selected', selected);
    button.setAttribute('aria-pressed', String(selected));
  });
  renderView();
}

$('upload-btn').addEventListener('click', () => $('file-input').click());
$('file-input').addEventListener('change', (event) => {
  const file = event.target.files?.[0];
  if (file) decodeImage(file, file.name);
  event.target.value = '';
});
$('camera-input').addEventListener('change', (event) => {
  const file = event.target.files?.[0];
  if (file) decodeImage(file, file.name || 'iPad photo');
  event.target.value = '';
});
$('camera-btn').addEventListener('click', openCamera);
$('bit-count').addEventListener('change', () => {
  if (state.currentFile && !state.busy) decodeImage(state.currentFile, state.currentLabel);
});
$('capture-btn').addEventListener('click', capture);
$('drop-zone').addEventListener('click', () => { if (!state.stream) $('file-input').click(); });
$('drop-zone').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (!state.stream) $('file-input').click(); }
});
document.addEventListener('dragover', (event) => event.preventDefault());
document.addEventListener('drop', (event) => {
  event.preventDefault();
  const file = event.dataTransfer?.files?.[0];
  if (file) decodeImage(file, file.name);
});
document.querySelectorAll('.tab').forEach((tab) => tab.addEventListener('click', () => { state.view = tab.dataset.view; renderView(); }));
document.querySelectorAll('[data-method]').forEach((button) => button.addEventListener('click', () => {
  if (!state.result || state.method === button.dataset.method) return;
  state.method = button.dataset.method;
  renderResult();
  openDestination(destinationFor(state.result.summary.methods[state.method], state.result.bit_count), null);
}));
$('copy-btn').addEventListener('click', async () => {
  const value = $('decimal').textContent;
  try { await navigator.clipboard.writeText(value); $('copy-btn').title = 'Copied!'; setTimeout(() => $('copy-btn').title = 'Copy decoded value', 1500); }
  catch { /* Clipboard access depends on browser permission. */ }
});
window.addEventListener('beforeunload', stopCamera);
window.addEventListener('beforeunload', releaseResultImages);
