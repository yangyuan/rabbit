'use strict';

const rabbit = require('../src');

async function main() {
  console.log('Focus a blank text document on the primary display within five seconds.');
  await rabbit.sleep(5000);

  await rabbit.input('Hello Rabbit!');
  await rabbit.press('Enter');
  await rabbit.input('This text was typed by JavaScript.');

  console.log('Open windows:');
  for (const listedWindow of await rabbit.window_list()) {
    console.log(`${listedWindow.id}: ${listedWindow.title} (PID ${listedWindow.pid}, bundle ${listedWindow.bundle_id ?? '-'})`);
    await rabbit.window_release(listedWindow.id);
  }

  const window = await rabbit.window_focused();
  if (!window) {
    console.log('No focused window found.');
    return;
  }

  try {
    const bounds = await rabbit.window_rect(window);
    if (bounds === null) {
      console.warn('Window geometry is unavailable; skipping mouse actions.');
      return;
    }
    const [left, top, width, height] = bounds;
    await rabbit.moveto(left + width / 2, top + height / 2);
    await rabbit.doubleclick();
    await rabbit.input('Mouse and keyboard automation.');
  } finally {
    await rabbit.window_release(window);
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});