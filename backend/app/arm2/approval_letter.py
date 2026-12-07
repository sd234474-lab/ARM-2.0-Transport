"""Letter contents only. Storage, naming and delivery belong to B3."""

import json
import os
import zipfile
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.arm2 import document_file_storage as files

WIDTH, HEIGHT, MARGIN = 1240, 1754, 94
TEXT_WIDTH = WIDTH - 2 * MARGIN
DEFAULT_SUBJECT = "О согласовании техники"
DEFAULT_BODY = "Просим согласовать технику по указанным контрактам. Объёмы кузовов приведены по справкам о тарировке."


def _font(size, bold=False):
    family = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for candidate in (family, Path("/usr/share/fonts/truetype/dejavu") / family,
                      windows / ("arialbd.ttf" if bold else "arial.ttf")):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    raise files.StorageUnavailable("Шрифт письма недоступен; письмо не выпущено")


def _lines(text, font, width):
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}" if line else word
            if font.getlength(candidate) <= width:
                line = candidate
                continue
            if line:
                yield line
            if font.getlength(word) <= width:
                line = word
                continue
            line = ""
            for char in word:
                if font.getlength(line + char) > width:
                    yield line
                    line = ""
                line += char
        yield line


class _LetterPages:
    def __init__(self):
        self.pages = []
        self.new_page()

    def new_page(self):
        page = Image.new("RGB", (WIDTH, HEIGHT), "white")
        self.pages.append(page)
        self.draw = ImageDraw.Draw(page)
        self.y = MARGIN

    def fits(self, height):
        return self.y + height <= HEIGHT - MARGIN

    def paragraph(self, text, font, *, x=MARGIN, width=TEXT_WIDTH, gap=0):
        if not text:
            return
        step = font.size + 10
        for line in _lines(text, font, width):
            if not self.fits(step):
                self.new_page()
            self.draw.text((x, self.y), line, fill="black", font=font)
            self.y += step
        self.y += gap

    @staticmethod
    def row(cells, widths, font):
        lines = [list(_lines(cell, font, width - 24)) for cell, width in zip(cells, widths, strict=True)]
        return lines, max(len(cell) for cell in lines) * (font.size + 10) + 20

    def draw_row(self, row, widths, font, *, header=False):
        lines, height = row
        x = MARGIN
        for cell, width in zip(lines, widths, strict=True):
            self.draw.rectangle((x, self.y, x + width, self.y + height),
                                fill="#f1f3f5" if header else "white", outline="#555555", width=2)
            for index, line in enumerate(cell):
                self.draw.text((x + 12, self.y + 10 + index * (font.size + 10)), line, fill="black", font=font)
            x += width
        self.y += height


def render_letter(path, numbers, rows, *, layout=None, attachment_count=0):
    layout = layout or {}
    normal, bold, small, heading = _font(25), _font(24, bold=True), _font(22), _font(30, bold=True)
    letter = _LetterPages()
    try:
        letter.paragraph(layout.get("sender"), bold, gap=18)
        registration = []
        if layout.get("number"):
            registration.append(f"№ {layout['number']}")
        if layout.get("date"):
            day = date.fromisoformat(layout["date"]).strftime("%d.%m.%Y")
            registration.append(f"от {day}" if registration else day)
        letter.paragraph(" ".join(registration), small, gap=18)
        letter.paragraph(layout.get("recipient"), normal, x=WIDTH - MARGIN - 530, width=530, gap=24)
        letter.paragraph(layout.get("subject") or DEFAULT_SUBJECT, heading, gap=8)
        letter.paragraph(f"Контракты № {numbers[0]} и № {numbers[1]}", normal, gap=16)
        letter.paragraph(layout.get("body", DEFAULT_BODY), normal, gap=24)

        widths = (97, 237, 247, 225, 246)
        header = letter.row(("№ п/п", "Тип ТС", "Тарировка\n(по справке)", "Марка", "Госномер"), widths, bold)
        step = small.size + 10
        max_lines = (HEIGHT - 2 * MARGIN - header[1] - 20) // step
        for index, vehicle in enumerate(rows, 1):
            values = (
                str(index), vehicle["type"] or "—", f"{vehicle['volume_m3']:g}".replace(".", ",") + " м³",
                vehicle["model"] or "—", vehicle["plate_number"],
            )
            cells, _ = letter.row(values, widths, small)
            for start in range(0, max(map(len, cells)), max_lines):
                part = [cell[start : start + max_lines] for cell in cells]
                height = max(map(len, part)) * step + 20
                if not letter.fits(height + (header[1] if index == 1 and not start else 0)):
                    letter.new_page()
                    letter.draw_row(header, widths, bold, header=True)
                elif index == 1 and not start:
                    letter.draw_row(header, widths, bold, header=True)
                letter.draw_row((part, height), widths, small)
        letter.y += 28
        if attachment_count:
            letter.paragraph(f"Приложение. Справки о тарировке ({attachment_count} шт.).", normal, gap=18)
        signature = layout.get("signature")
        if signature and not letter.fits(sum(1 for _ in _lines(signature, normal, TEXT_WIDTH)) * (normal.size + 10)):
            letter.new_page()
        letter.paragraph(signature, normal)
        if len(letter.pages) > 1:
            for index, page in enumerate(letter.pages, 1):
                ImageDraw.Draw(page).text((WIDTH - MARGIN, HEIGHT - MARGIN + 30),
                                          f"{index} / {len(letter.pages)}", fill="#444444", font=small, anchor="rt")
        letter.pages[0].save(
            path, format="PDF", resolution=150, save_all=True, append_images=letter.pages[1:],
            title=layout.get("subject") or DEFAULT_SUBJECT, subject=" / ".join(numbers),
        )
    finally:
        for page in letter.pages:
            page.close()


def render_package(path, letter_path, letter_name, snapshots, originals, *, emitted_names=None):
    # Files have globally unique platform names. Never extract client ZIP members.
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.write(letter_path, files.original_name(letter_name))
        total = letter_path.stat().st_size
        seen = set()
        names = {letter_name, "manifest.json"}
        for original in originals:
            if original.id in seen:
                continue
            seen.add(original.id)
            name = files.original_name(emitted_names[original.id] if emitted_names is not None else original.stored_name)
            if name in names:
                raise ValueError("В комплекте совпали имена оригиналов; выпуск остановлен")
            names.add(name)
            total += original.size
            if total > 256 * 1024 * 1024:
                raise ValueError("Комплект превышает 256 МиБ; выберите меньше машин")
            local = files.download(original)
            try:
                package.write(local, name)
            finally:
                local.unlink(missing_ok=True)
        package.writestr("manifest.json", json.dumps(snapshots, ensure_ascii=False, indent=2))
