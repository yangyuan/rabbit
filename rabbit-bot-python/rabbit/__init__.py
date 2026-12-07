from ._contracts import RabbitError
from ._controller import Rabbit

__version__ = "0.2.0"

_default = Rabbit()
log = _default.log
sleep = _default.sleep
keep_awake = _default.keep_awake
press = _default.press
input = _default.input
moveto = _default.moveto
click = _default.click
doubleclick = _default.doubleclick
rightclick = _default.rightclick
scroll = _default.scroll
position = _default.position
dimensions = _default.dimensions
screen = _default.screen
screenshot = _default.screenshot
findcolor = _default.findcolor
window_list = _default.window_list
window_find = _default.window_find
window_focused = _default.window_focused
window_rect = _default.window_rect
window_release = _default.window_release
keyboard_press_vkey = _default.keyboard_press_vkey
keyboard_press_native = _default.keyboard_press_native
mouse_get_cursor = _default.mouse_get_cursor
mouse_get_cursor_id = _default.mouse_get_cursor_id
mouse_get_cursor_hash = _default.mouse_get_cursor_hash
system_hotkey = _default.system_hotkey
capability = _default.capability
permissions = _default.permissions
coordinate_mode = _default.coordinate_mode
pause = _default.pause
resume = _default.resume
cancel = _default.cancel
reset = _default.reset