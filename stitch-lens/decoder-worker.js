// Python and its image-processing libraries run inside this device's browser.
// The image and generated visualizations never leave this worker.
const PYODIDE_BASE = 'https://cdn.jsdelivr.net/pyodide/v0.29.1/full/';
const OUTPUT_IMAGES = [
  '01_hsv_mask.png',
  '02_kmean_all_stitches_0_1_M.png',
  '03_kmean_traversal_decode.png',
  '02_nearest_length_all_stitches_0_1_M.png',
  '03_nearest_length_traversal_decode.png',
];
let runtimePromise;
let runNumber = 0;

function status(message) {
  self.postMessage({ type: 'status', message });
}

async function getRuntime() {
  if (!runtimePromise) runtimePromise = (async () => {
    status('Loading the on-device decoder…');
    const { loadPyodide } = await import(`${PYODIDE_BASE}pyodide.mjs`);
    const pyodide = await loadPyodide({ indexURL: PYODIDE_BASE });
    status('Loading OpenCV and scientific libraries…');
    await pyodide.loadPackage(['numpy', 'scipy', 'opencv-python']);
    pyodide.FS.mkdir('/stitch_app');
    for (const name of ['settings.py', 'protocol.py', 'decode.py']) {
      const response = await fetch(`./python/${name}`);
      if (!response.ok) throw new Error(`Could not load ${name}.`);
      pyodide.FS.writeFile(`/stitch_app/${name}`, new Uint8Array(await response.arrayBuffer()));
    }
    pyodide.runPython("import sys; sys.path.insert(0, '/stitch_app'); import settings, decode");
    status('Decoder ready');
    return pyodide;
  })();
  return runtimePromise;
}

async function decodeOnDevice({ id, image, mime, bitCount }) {
  const pyodide = await getRuntime();
  const started = performance.now();
  const runDir = `/tmp/stitch-${++runNumber}`;
  const extension = mime === 'image/png' ? '.png' : mime === 'image/webp' ? '.webp' : '.jpg';
  const inputPath = `${runDir}/photo${extension}`;
  const outputDir = `${runDir}/output`;
  pyodide.FS.mkdir(runDir);
  pyodide.FS.mkdir(outputDir);
  try {
    pyodide.FS.writeFile(inputPath, new Uint8Array(image));
    pyodide.globals.set('stitch_input_path', inputPath);
    pyodide.globals.set('stitch_output_path', outputDir);
    pyodide.globals.set('stitch_bit_count', bitCount);
    status('Finding stitches and decoding…');
    pyodide.runPython(`
from pathlib import Path
from contextlib import redirect_stdout
import io
import settings, decode
settings.IMAGE_PATH = Path(stitch_input_path)
settings.OUTPUT_DIR = Path(stitch_output_path)
settings.DATA_BIT_COUNT = stitch_bit_count
settings.CLASSIFICATION_MODE = 'both'
settings.ENABLE_GROUND_TRUTH_TEST = False
settings.SAVE_HSV_COMPARISON_IMAGE = False
settings.SAVE_HSV_SCORE_CSV = False
settings.SAVE_CSV = False
with redirect_stdout(io.StringIO()):
    decode.main()
`);
    const summary = JSON.parse(pyodide.FS.readFile(`${outputDir}/classification_comparison.json`, { encoding: 'utf8' }));
    const images = {};
    const transfers = [];
    for (const name of OUTPUT_IMAGES) {
      const path = `${outputDir}/${name}`;
      if (!pyodide.FS.analyzePath(path).exists) continue;
      const bytes = pyodide.FS.readFile(path);
      images[name] = bytes.buffer;
      transfers.push(bytes.buffer);
    }
    self.postMessage({
      type: 'result', id, summary, images, bit_count: bitCount,
      processing_seconds: Math.round((performance.now() - started) / 100) / 10,
    }, transfers);
  } finally {
    pyodide.globals.delete('stitch_input_path');
    pyodide.globals.delete('stitch_output_path');
    pyodide.globals.delete('stitch_bit_count');
    pyodide.globals.set('stitch_cleanup_path', runDir);
    try { pyodide.runPython('import shutil; shutil.rmtree(stitch_cleanup_path)'); }
    finally { pyodide.globals.delete('stitch_cleanup_path'); }
  }
}

self.onmessage = async ({ data }) => {
  try {
    if (data.type === 'init') {
      await getRuntime();
      self.postMessage({ type: 'ready' });
    } else if (data.type === 'decode') {
      await decodeOnDevice(data);
    }
  } catch (error) {
    self.postMessage({ type: 'error', id: data.id, message: error?.message || String(error) });
  }
};
