"""Pinned app-owned direct glyph rendering for the compact visual evidence.

The existing Inter TTFs are complementary Cyrillic/Latin subsets. Render
QGlyphRun from their verified bytes, never Qt's profile-dependent fallback.
No system font discovery, no untrusted label, no user data, no writes.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

PINS={
    "ascii":("3a23.ttf",122640,"7fbc8dd153649225139aec0e880f4a76a0b0af519cdaaa434e0fea365a6e655d"),
    "cyr":("4788.ttf",34728,"677e07fa9fc4af6acebae1c06f512e6f5a59ce877cfd6380beb0fd3931743863"),
}

class GlyphUnavailable(RuntimeError):
    pass

@dataclass(frozen=True)
class GlyphEvidence:
    source:str
    size_px:int
    glyph_count:int
    width:float
    height:float

class VisionGlyphs:
    def __init__(self):
        from PySide6.QtCore import QByteArray
        from PySide6.QtGui import QRawFont,QFont
        self._fonts={}
        root=Path(__file__).resolve().parent
        for key,(name,length,digest) in PINS.items():
            path=root/name
            try:
                # Bound read and attest bytes before parsing; no TOCTOU between
                # verification and loading, because QRawFont receives those bytes.
                with path.open("rb") as stream:data=stream.read(length+1)
            except OSError as exc:raise GlyphUnavailable("font_missing") from exc
            if len(data)!=length or sha256(data).hexdigest()!=digest:
                raise GlyphUnavailable("font_pin_mismatch")
            raw=QRawFont()
            raw.loadFromData(QByteArray(data),18,QFont.HintingPreference.PreferNoHinting)
            if not raw.isValid() or raw.familyName()!="Inter":
                raise GlyphUnavailable("font_invalid")
            self._fonts[key]=raw

    def draw(self,painter,text,rect,*,source,sizes,color):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QGlyphRun
        if (type(text) is not str or not 1<=len(text)<=24 or source not in self._fonts
                or not all(type(n) is int and 8<=n<=26 for n in sizes)):
            raise GlyphUnavailable("label_invalid")
        raw=self._fonts[source]
        if any(not raw.supportsCharacter(ord(c)) for c in text):
            raise GlyphUnavailable("glyph_missing")
        for size in sizes:
            raw.setPixelSize(size)
            indexes=raw.glyphIndexesForString(text)
            if len(indexes)!=len(text) or not indexes or any(i<=0 for i in indexes):
                raise GlyphUnavailable("glyph_missing")
            advances=raw.advancesForGlyphIndexes(indexes)
            if len(advances)!=len(indexes):
                raise GlyphUnavailable("glyph_invalid")
            positions=[];x=0.;y=0.;left=0.;right=0.;top=float("inf");bottom=float("-inf")
            for index,advance in zip(indexes,advances):
                positions.append(QPointF(x,y))
                box=raw.boundingRect(index)
                if box.isEmpty():
                    raise GlyphUnavailable("glyph_empty")
                left=min(left,x+box.left());right=max(right,x+box.right())
                top=min(top,y+box.top());bottom=max(bottom,y+box.bottom())
                x+=advance.x();y+=advance.y()
            right=max(right,x)
            width=right-left;height=bottom-top
            if width>rect.width()-2 or height>rect.height()-2 or width<=0 or height<=0:
                continue
            run=QGlyphRun()
            run.setRawFont(raw);run.setGlyphIndexes(indexes);run.setPositions(positions)
            # Direct raw glyph run uses exact memory-loaded font, no family
            # resolution and no silent fallback. Position ink within the rect.
            painter.setPen(color)
            baseline=QPointF(float(rect.left())+1-left,float(rect.top())+(rect.height()-height)/2-top)
            painter.drawGlyphRun(baseline,run)
            return GlyphEvidence(source,size,len(indexes),width,height)
        raise GlyphUnavailable("label_does_not_fit")

