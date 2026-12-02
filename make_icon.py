"""Draws the program icon (icon.png + multi-size icon.ico): a glass-blue rounded tile with a bold B and radio-wave arcs.
Original artwork; it does not copy any manufacturer logo."""
from PIL import Image, ImageDraw, ImageFilter, ImageFont

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# glossy blue tile: vertical gradient, rounded corners
grad = Image.new("RGBA", (S, S))
px = grad.load()
for y in range(S):
    t = y / (S - 1)
    r = int(0x2F + (0x0C - 0x2F) * t); g = int(0x6F + (0x2A - 0x6F) * t); b = int(0xC8 + (0x55 - 0xC8) * t)
    for x in range(S):
        px[x, y] = (r, g, b, 255)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((24, 24, S - 24, S - 24), radius=190, fill=255)
img.paste(grad, (0, 0), mask)

# glass sheen on the upper half
sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(sheen)
d.rounded_rectangle((44, 44, S - 44, S // 2 - 20), radius=170, fill=(255, 255, 255, 70))
sheen.putalpha(Image.composite(sheen.getchannel("A"), Image.new("L", (S, S), 0), mask))
img = Image.alpha_composite(img, sheen)

# cyan rim
d = ImageDraw.Draw(img)
d.rounded_rectangle((24, 24, S - 24, S - 24), radius=190, outline=(40, 200, 230, 255), width=14)

# bold white B with a soft shadow
font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 700)
text_box = d.textbbox((0, 0), "B", font=font)
tw, th = text_box[2] - text_box[0], text_box[3] - text_box[1]
pos = (S // 2 - tw // 2 - text_box[0] - 60, S // 2 - th // 2 - text_box[1] + 20)
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(shadow).text((pos[0] + 10, pos[1] + 14), "B", font=font, fill=(0, 0, 0, 170))
img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(14)))
ImageDraw.Draw(img).text(pos, "B", font=font, fill=(255, 255, 255, 255))

# radio-wave arcs (amber) coming off the top right of the B
d = ImageDraw.Draw(img)
cx, cy = 640, 400
for i, r in enumerate((130, 215, 300)):
    d.arc((cx - r, cy - r, cx + r, cy + r), start=-60, end=20, fill=(255, 200, 80, 255 - i * 25), width=34)
d.ellipse((cx - 30, cy - 30, cx + 30, cy + 30), fill=(255, 200, 80, 255))

img.save("icon.png")
img.resize((256, 256), Image.LANCZOS).save("icon_preview.png")
img.save("icon.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
print("icon written")
