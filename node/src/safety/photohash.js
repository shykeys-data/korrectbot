"use strict";
// Perceptual "difference hash" of a profile photo, used to spot impersonators who copy an admin's picture.
// JPEG decoding uses the optional pure-JavaScript package `jpeg-js` (installed automatically from
// package.json by `npm install`). If it isn't available, the photo check is simply skipped.

let jpeg = null;
try { jpeg = require("jpeg-js"); } catch { /* optional */ }

const available = () => Boolean(jpeg);

/** 64-bit dHash (as BigInt) from RGBA pixels */
function dhashFromRgba(width, height, data) {
  // grayscale + box-resize to 9x8
  const W = 9, H = 8;
  const gray = new Array(W * H).fill(0);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const x0 = Math.floor((x * width) / W), x1 = Math.max(x0 + 1, Math.floor(((x + 1) * width) / W));
      const y0 = Math.floor((y * height) / H), y1 = Math.max(y0 + 1, Math.floor(((y + 1) * height) / H));
      let sum = 0, n = 0;
      for (let yy = y0; yy < y1; yy++) {
        for (let xx = x0; xx < x1; xx++) {
          const i = (yy * width + xx) * 4;
          sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
          n++;
        }
      }
      gray[y * W + x] = sum / n;
    }
  }
  let bits = 0n;
  for (let y = 0; y < H; y++) for (let x = 0; x < 8; x++) bits = (bits << 1n) | (gray[y * W + x] > gray[y * W + x + 1] ? 1n : 0n);
  return bits;
}

function photoHash(buffer) {
  if (!jpeg) return null;
  try {
    const img = jpeg.decode(buffer, { useTArray: true, maxMemoryUsageInMB: 64 });
    return dhashFromRgba(img.width, img.height, img.data);
  } catch {
    return null;
  }
}

function hamming(a, b) {
  let x = a ^ b, n = 0;
  while (x) { n += Number(x & 1n); x >>= 1n; }
  return n;
}

module.exports = { photoHash, dhashFromRgba, hamming, available };
