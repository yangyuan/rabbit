'use strict';

const { getFFI } = require('./native');
const { Rabbit } = require('./controller');
const { RabbitError } = require('./contracts');

getFFI();
const instance = new Rabbit();

module.exports = {
  Rabbit, RabbitError, __version__: '0.2.0',
  log: instance.log.bind(instance),
  sleep: instance.sleep.bind(instance),
  keep_awake: instance.keep_awake.bind(instance),
  press: instance.press.bind(instance),
  input: instance.input.bind(instance),
  moveto: instance.moveto.bind(instance),
  click: instance.click.bind(instance),
  doubleclick: instance.doubleclick.bind(instance),
  rightclick: instance.rightclick.bind(instance),
  scroll: instance.scroll.bind(instance),
  position: instance.position.bind(instance),
  dimensions: instance.dimensions.bind(instance),
  screen: instance.screen.bind(instance),
  screenshot: instance.screenshot.bind(instance),
  findcolor: instance.findcolor.bind(instance),
  window_list: instance.window_list.bind(instance),
  window_find: instance.window_find.bind(instance),
  window_focused: instance.window_focused.bind(instance),
  window_rect: instance.window_rect.bind(instance),
  window_release: instance.window_release.bind(instance),
  keyboard_press_vkey: instance.keyboard_press_vkey.bind(instance),
  keyboard_press_native: instance.keyboard_press_native.bind(instance),
  mouse_get_cursor: instance.mouse_get_cursor.bind(instance),
  mouse_get_cursor_id: instance.mouse_get_cursor_id.bind(instance),
  mouse_get_cursor_hash: instance.mouse_get_cursor_hash.bind(instance),
  system_hotkey: instance.system_hotkey.bind(instance),
  capability: instance.capability.bind(instance),
  permissions: instance.permissions.bind(instance),
  coordinate_mode: instance.coordinate_mode.bind(instance),
  pause: instance.pause.bind(instance),
  resume: instance.resume.bind(instance),
  cancel: instance.cancel.bind(instance),
  reset: instance.reset.bind(instance),
};