"""Draw the original SETI Commons radio array engraving. No external media or network."""
from math import sin, cos, pi
from pathlib import Path
from random import Random

rng = Random(1960)
out = []
add = out.append
ink, red = "#242228", "#981633"


def path(d, width=.7, fill="none", attrs=""):
    add(f'<path d="{d}" stroke-width="{width}" fill="{fill}" {attrs}/>')


def dot(x, y, r, colour=ink):
    add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{colour}" stroke="none"/>')


def lines(points, closed=False):
    return "M" + " ".join(f"{x:.1f},{y:.1f}" for x, y in points) + ("Z" if closed else "")


def radio():
    # Alt-azimuth mounting, turntable and elevation bearing.
    add('<g id="scope" stroke-linejoin="round">')
    path("M-49 0V-13H49V0Z M-58 0H58", 2, "white")
    path("M-48 -13L-32 -26H32L48 -13Z M-34 -26H34V-31H-34Z", 2, "url(#hatch)")
    path("M-32 -31L-16 -121H16L32 -31Z", 2.2, "white")
    path("M-16 -121L-7 -31H32L16 -121Z", 1, "url(#dense)")
    path("M-30 -31L-12 -115L-5 -31M-27 -53H26M-23 -76H22M-19 -97H19", 2)
    for n in range(4):
        w, y = 32-4*n, -31-22*n
        path(f"M{-w} {y}L{w-4} {y-22}H{-w+4}L{w} {y}Z", 1.6)
    path("M-40 -28H40V-35H-40Z M-29 -88H30V-93H-29Z", 2, "white")
    for n in range(9):
        x = -40+n*10
        path(f"M{x} -35v-9h-10" if n else "M-40 -35v-9")
    path("M-43 -108H23L40 -137H-43Z", 2.2, "url(#dense)")
    add('<g transform="translate(-42 -190) rotate(-31)">')
    # Triangulated steel radial ribs under the parabolic reflector.
    def y(x, depth):
        return depth*(1-(x/198)**2)
    lower = [(i, y(i, 94)) for i in range(-198, 199, 9)]
    upper = [(i, y(i, 65)) for i in range(-198, 199, 9)]
    path(lines(lower + upper[::-1], True), 2, "white")
    for i in range(44):
        path(lines([lower[i], upper[i], lower[i+1]]), 1.35)
        if 3 < i < 41:
            path(lines([upper[i], lower[i], upper[i+1]]), .6)
    path(lines([(x,y(x,81)) for x,_ in lower]), 2)
    path("M-198 0Q0 133 198 0Z", 2, "url(#hatch)")
    path("M-198 0Q0 121 198 0Q0 131 -198 0Z", 1.5, ink)
    for n in range(49):
        t = pi*n/48
        x = 198*cos(t)
        path(f"M{x:.1f} {39*sin(t):.1f}L{x*.96:.1f} {y(x*.96,64):.1f}", .75)
    # Foreshortened aperture with a projected orthogonal wire grid.
    add('<ellipse rx="198" ry="39" fill="white" stroke-width="2.8"/>')
    for i in range(-19,20):
        x = i*9.9
        h = 39*(1-(x/198)**2)**.5
        path(f"M{x:.1f} {-h:.1f}Q{x*1.03:.1f} 16 {x:.1f} {h:.1f}", .54)
    for i in range(-7,8):
        h = i/8
        w = 198*(1-h*h)**.5
        path(f"M{-w:.1f} {h*39:.1f}Q0 {h*39+28*(1-h*h):.1f} {w:.1f} {h*39:.1f}", .48)
    path("M-191 11Q0 84 191 11M-184 17Q0 86 184 17", 1.4)
    path("M-168 -20L-6 -109H6L168 -20M-110 32L-9 -108H9L110 32", 2.2)
    path("M-101 35L-9 -105M101 35L9 -105M-59 -34L-8 -110M59 -34L8 -110", 1.2)
    path("M-10 -122H10L8 -99H-8Z M-14 -111H14 M-7 -123V-130H7V-123", 2, "url(#dense)")
    path("M-12 -116H12V-109H-12Z", 1, ink)
    add('</g>')
    dot(0,-114,15)
    dot(0,-114,10,"white")
    dot(0,-114,7)
    path("M-51 -2H52M-47 -7H47M-31 -87V-101H27V-92",1.1)
    add('</g>')


add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 550 392" stroke="{ink}" fill="none">')
add('<defs>')
for name, pitch in (("hatch",3),("dense",1.7)):
    add(f'<pattern id="{name}" width="{pitch}" height="{pitch}" patternUnits="userSpaceOnUse" patternTransform="rotate(31)">')
    path(f"M0 0V{pitch}",1.6)
    add('</pattern>')
radio()
add('</defs>')
# Sky, sight line and reticle. This is an illustration, not observation data.
add(f'<g stroke="{red}">')
for r in (89,142,196,249,302,355):
    add(f'<circle cx="188" cy="26" r="{r}" opacity=".24" stroke-width=".65" stroke-dasharray="2 4"/>')
for d in ("M48 218Q222 84 518 44","M35 232Q233 84 523 51"):
    path(d,.55,attrs='opacity=".45"')
path("M188 26L277 176",1,attrs='stroke-dasharray="4 4"')
path("M169 26h38M188 7v38",.95)
add('<circle cx="188" cy="26" r="11" stroke-width=".8"/>')
dot(188,26,4.2,red)
add('</g>')
for n in range(200):
    x, y = rng.uniform(12,542),rng.uniform(10,322)
    if (x-188)**2+(y-26)**2 < 500:
        continue
    if n%19==0:
        path(f"M{x-3:.1f} {y:.1f}h6m-3 -3v6",.8)
    else:
        dot(x,y,rng.choice([.42,.6,.8,1,1.25]), red if n%9==0 else ink)
for k in range(3):
    ridge=[]
    for x in range(5,550,4):
        y=323+k*14+8*sin(x/50+k*5)+6*sin(x/19+k)+rng.uniform(-2,2)
        ridge.append((x,y))
    path(lines(ridge)+ "L549 367H5Z",.6,"white",attrs='stroke="none"')
    path(lines(ridge),.65)
    path(" ".join(f"M{x} {y:.1f}l-4 5" for x,y in ridge if x>10 and rng.random()>.28),.46)
add('<use href="#scope" transform="translate(93 355) scale(.255)"/>')
add('<use href="#scope" transform="translate(503 354) scale(-.21 .21)"/>')
add('<use href="#scope" transform="translate(320 356)"/>')
for i in range(6):
    path(" ".join(f"M{x} {358+4*i}h{rng.randint(2,21)}" for x in range(18+29*i,514-29*i,23) if rng.random()>.33),.65)
path("M10 356H539",1.2)
add('</svg>')
(Path(__file__).resolve().parents[1]/"openseti/static/radio-array.svg").write_text("".join(out), encoding="ascii")
