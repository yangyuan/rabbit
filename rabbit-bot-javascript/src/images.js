'use strict';

const { RabbitError } = require('./contracts');

function validate(frame) {
  if (!Number.isInteger(frame.width) || !Number.isInteger(frame.height) || frame.width <= 0 || frame.height <= 0
      || frame.width * frame.height > 134217728 || !Buffer.isBuffer(frame.rgba)
      || frame.rgba.length !== frame.width * frame.height * 4) {
    throw new RabbitError('platform_error', 'Capture returned an invalid RGBA buffer');
  }
}

async function normalize(frame, width, height) {
  validate(frame);
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0 || width * height > 134217728) {
    throw new RabbitError('platform_error', 'Invalid logical display dimensions');
  }
  if (width === frame.width && height === frame.height) return frame;
  const sharp = require('sharp');
  const rgba = await sharp(frame.rgba, { raw: { width: frame.width, height: frame.height, channels: 4 } })
    .resize(width, height, { fit: 'fill', kernel: 'nearest' }).raw().toBuffer();
  return { width, height, rgba };
}

async function findColor(frame, color, left, top, width, height, tolerance, checkpoint, adaptive = false) {
  validate(frame);
  if (left + width > frame.width || top + height > frame.height) {
    throw new RabbitError('invalid_argument', 'Search rectangle must fit inside the primary display');
  }
  const target = [(color >>> 16) & 255, (color >>> 8) & 255, color & 255];
  const limit = Math.floor(tolerance * 512 * 0.618);
  const targetBrightness = target[0] + target[1] + target[2];
  let minimumBrightness = 0;
  if (adaptive) {
    let totalBrightness = 0;
    for (let row = top; row < top + height; row++) {
      if ((row - top) % 32 === 0) {
        await new Promise(resolve => setImmediate(resolve));
        await checkpoint();
      }
      for (let column = left; column < left + width; column++) {
        const offset = (row * frame.width + column) * 4;
        totalBrightness += frame.rgba[offset] + frame.rgba[offset + 1] + frame.rgba[offset + 2];
      }
    }
    minimumBrightness = Math.max(12, totalBrightness / (width * height) * 0.1);
  }
  const centerX = left + (width - 1) / 2;
  const centerY = top + (height - 1) / 2;
  let best = Infinity;
  let result = [-1, -1];
  for (let row = top; row < top + height; row++) {
    if ((row - top) % 32 === 0) {
      await new Promise(resolve => setImmediate(resolve));
      await checkpoint();
    }
    for (let column = left; column < left + width; column++) {
      const offset = (row * frame.width + column) * 4;
      if (adaptive) {
        const red = frame.rgba[offset], green = frame.rgba[offset + 1], blue = frame.rgba[offset + 2];
        const brightness = red + green + blue;
        if (brightness < minimumBrightness) continue;
        const difference = Math.abs(red * targetBrightness - brightness * target[0])
          + Math.abs(green * targetBrightness - brightness * target[1])
          + Math.abs(blue * targetBrightness - brightness * target[2]);
        if (difference > brightness * (tolerance * targetBrightness)) continue;
      } else {
        const red = frame.rgba[offset] - target[0];
        const green = frame.rgba[offset + 1] - target[1];
        const blue = frame.rgba[offset + 2] - target[2];
        let difference = Math.abs(red) + Math.abs(green) + Math.abs(blue);
        if ((red > 0 && green > 0 && blue > 0) || (red < 0 && green < 0 && blue < 0)) {
          difference -= Math.min(Math.abs(red), Math.abs(green), Math.abs(blue));
        }
        if (difference > limit) continue;
      }
      const distance = (column - centerX) ** 2 + (row - centerY) ** 2;
      if (distance < best) { best = distance; result = [column, row]; }
    }
  }
  return result;
}

module.exports = { normalize, findColor };