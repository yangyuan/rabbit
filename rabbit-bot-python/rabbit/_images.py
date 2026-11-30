from PIL import Image, ImageMath, ImageStat

from ._contracts import Frame, RabbitError


def image(frame: Frame) -> Image.Image:
    if (
        frame.width <= 0 or frame.height <= 0
        or frame.width * frame.height > 134217728
        or len(frame.rgba) != frame.width * frame.height * 4
    ):
        raise RabbitError("platform_error", "Capture returned an invalid RGBA buffer")
    return Image.frombytes("RGBA", (frame.width, frame.height), frame.rgba)


def normalize(frame: Frame, width: int, height: int) -> Frame:
    source = image(frame)
    if width <= 0 or height <= 0 or width * height > 134217728:
        raise RabbitError("platform_error", "Invalid logical display dimensions")
    if source.size != (width, height):
        source = source.resize((width, height), Image.Resampling.NEAREST)
    return Frame(width, height, source.tobytes())


def find_color(frame: Frame, color: int, left: int, top: int, width: int, height: int, tolerance: float, adaptive: bool = False) -> tuple[int, int]:
    if left + width > frame.width or top + height > frame.height:
        raise RabbitError("invalid_argument", "Search rectangle must fit inside the primary display")
    region = image(frame).crop((left, top, left + width, top + height)).convert("RGB")
    channels = tuple(channel.convert("I") for channel in region.split())
    target = ((color >> 16) & 255, (color >> 8) & 255, color & 255)
    limit = int(tolerance * 512 * 0.618)
    target_brightness = sum(target)
    minimum_brightness = max(12, sum(ImageStat.Stat(region).mean) * 0.1) if adaptive else 0

    def expression(bands):
        if adaptive:
            brightness = bands["red"] + bands["green"] + bands["blue"]
            difference = (
                abs(bands["red"] * target_brightness - brightness * target[0])
                + abs(bands["green"] * target_brightness - brightness * target[1])
                + abs(bands["blue"] * target_brightness - brightness * target[2])
            )
            return (brightness >= minimum_brightness) * (difference <= brightness * (tolerance * target_brightness))
        red = bands["red"] - target[0]
        green = bands["green"] - target[1]
        blue = bands["blue"] - target[2]
        red_abs, green_abs, blue_abs = abs(red), abs(green), abs(blue)
        smallest = (
            red_abs * ((red_abs <= green_abs) & (red_abs <= blue_abs))
            + green_abs * ((green_abs < red_abs) & (green_abs <= blue_abs))
            + blue_abs * ((blue_abs < red_abs) & (blue_abs < green_abs))
        )
        same_sign = ((red > 0) & (green > 0) & (blue > 0)) | ((red < 0) & (green < 0) & (blue < 0))
        return (red_abs + green_abs + blue_abs - smallest * same_sign) <= limit

    mask = ImageMath.lambda_eval(expression, red=channels[0], green=channels[1], blue=channels[2]).convert("L")
    bounds = mask.getbbox()
    if bounds is None:
        return -1, -1
    center_x, center_y = (width - 1) / 2, (height - 1) / 2
    split = width // 2
    best = None
    for row in sorted(range(bounds[1], bounds[3]), key=lambda value: (abs(value - center_y), value)):
        vertical = (row - center_y) ** 2
        if best is not None and vertical > best[0]:
            break
        candidates = []
        if split:
            earlier = mask.crop((0, row, split, row + 1)).getbbox()
            if earlier:
                candidates.append(earlier[2] - 1)
        later = mask.crop((split, row, width, row + 1)).getbbox()
        if later:
            candidates.append(split + later[0])
        for column in candidates:
            candidate = ((column - center_x) ** 2 + vertical, row, column)
            if best is None or candidate < best:
                best = candidate
    return (-1, -1) if best is None else (left + best[2], top + best[1])