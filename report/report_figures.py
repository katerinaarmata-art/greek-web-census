"""The four figures of the report, drawn from the files in census_out/ at the size they have on the page.

    python report/report_figures.py        # writes report/figure1.png ... figure4.png
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

from report_numbers import load

HERE = os.path.dirname(os.path.abspath(__file__))
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, GRAY = "#257de0", "#c2c2c2"
W, H = 3.30, 2.30                                       # inches: two figures side by side on an A4 page

family = "DejaVu Sans"
for path in font_manager.findSystemFonts():             # the report is set in Calibri / Carlito
    if os.path.basename(path).lower().startswith("carlito"):
        font_manager.fontManager.addfont(path)
        family = "Carlito"
plt.rcParams.update({
    "font.family": family, "font.size": 8, "text.color": INK, "axes.labelcolor": INK2,
    "axes.edgecolor": AXIS, "axes.linewidth": 0.7, "xtick.color": AXIS, "ytick.color": AXIS,
    "xtick.labelcolor": INK2, "ytick.labelcolor": INK2, "xtick.major.width": 0.7, "ytick.major.width": 0.7,
    "xtick.major.size": 2.5, "ytick.major.size": 2.5,
    "axes.spines.top": False, "axes.spines.right": False, "grid.color": GRID, "grid.linewidth": 0.7,
    "axes.axisbelow": True, "savefig.dpi": 400, "figure.facecolor": "white", "savefig.facecolor": "white",
})


def save(fig, name):
    fig.savefig(os.path.join(HERE, name), dpi=400)
    plt.close(fig)
    print("saved report/" + name)


def figure1(F):
    """Outcome of the homepage test for every tested domain."""
    st, total = F["status"], F["tested"]
    cats = [("Greek homepage (our list)", st["greek"]), ("homepage is not Greek", st["not_greek"]),
            ("name does not resolve", st["no_dns"]), ("HTTP error (403, 404, ...)", st["http_error"]),
            ("no answer or broken TLS", st["down"]), ("not allowed by robots.txt", st["robots"]),
            ("homepage without words", st["blank"]), ("other", st["redirect_platform"] + st["not_html"])]
    assert sum(v for _, v in cats) == total
    fig, ax = plt.subplots(figsize=(W, H))
    y = np.arange(len(cats))[::-1]
    values = [v for _, v in cats]
    ax.barh(y, values, height=0.62, color=[BLUE] + [GRAY] * (len(cats) - 1))
    for yi, v in zip(y, values):
        ax.text(v + total * 0.012, yi, "{:,} ({:.1f}%)".format(v, 100 * v / total), va="center", ha="left", fontsize=7.5, color=INK)
    ax.set_yticks(y)
    ax.set_yticklabels([c for c, _ in cats], color=INK, fontsize=8)
    ax.tick_params(axis="y", length=0)
    ax.set_xlim(0, max(values) * 1.62)
    ax.set_xticks([0, 50000, 100000, 150000])
    ax.set_xticklabels(["0", "50k", "100k", "150k"], fontsize=7.5)
    ax.set_xlabel("domains", fontsize=8)
    ax.spines["left"].set_visible(False)
    fig.subplots_adjust(left=0.415, right=0.995, top=0.985, bottom=0.155)
    save(fig, "figure1.png")


def figure2(F):
    """Greek share of every homepage that has words."""
    shares = np.array(F["shares"])
    edges = np.linspace(0, 1, 41)
    count, _ = np.histogram(shares, bins=edges)
    assert count[20:].sum() == F["status"]["greek"]      # the bars from 0.5 on are exactly the list
    fig, ax = plt.subplots(figsize=(W, H))
    mid = (edges[:-1] + edges[1:]) / 2
    ax.bar(mid, count, width=0.019, color=[GRAY if m < 0.5 else BLUE for m in mid])
    ax.axvline(0.5, color=INK, linewidth=0.9)
    ax.text(0.515, count.max() * 0.93, "rule: 0.5 or more", fontsize=7.5, color=INK, va="center")
    ax.text(0.045, count.max() * 0.60, "no Greek\nwords at all:\n{:,}".format(F["share_zero"]), fontsize=7.5, color=INK2, va="center", ha="left")
    ax.set_xlim(-0.02, 1.02)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_xticklabels(["0", "0.25", "0.5", "0.75", "1"], fontsize=7.5)
    ax.set_yticks([0, 20000, 40000, 60000, 80000])
    ax.set_yticklabels(["0", "20k", "40k", "60k", "80k"], fontsize=7.5)
    ax.yaxis.grid(True)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("Greek share of the words on the homepage", fontsize=8)
    ax.set_ylabel("homepages", fontsize=8)
    fig.subplots_adjust(left=0.135, right=0.985, top=0.975, bottom=0.165)
    save(fig, "figure2.png")


def figure3(F):
    """Share of Greek homepages by where the name came from."""
    g = F["groups"]
    sources = [(".gr names in Common Crawl", g["cc_gr"]), (".cy names in Common Crawl", g["cc_cy"]),
               ("Greek-script names (.ελ, IDN)", g["cc_greek_script"]), ("links: .gr names not in Common Crawl", g["links_gr"]),
               ("links: .com, .eu and other endings", g["links_other"])]
    assert sum(v["greek"] for _, v in sources) == F["N"] and sum(v["tested"] for _, v in sources) == F["tested"]
    fig, ax = plt.subplots(figsize=(W, H))
    y = np.arange(len(sources))[::-1] * 1.0
    rate = [100 * v["greek"] / v["tested"] for _, v in sources]
    ax.barh(y, rate, height=0.36, color=BLUE)
    for yi, (name, v), r in zip(y, sources, rate):
        ax.text(0, yi + 0.27, name, va="bottom", ha="left", fontsize=8, color=INK)
        ax.text(r + 1.5, yi, "{:.0f}%   ({:,} Greek of {:,} tested)".format(r, v["greek"], v["tested"]), va="center", ha="left", fontsize=7.5, color=INK)
    ax.set_yticks([])
    ax.set_ylim(-0.45, len(sources) - 1 + 0.75)
    ax.set_xlim(0, 135)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xticklabels(["0", "25", "50", "75", "100"], fontsize=7.5)
    ax.set_xlabel("tested domains with a Greek homepage (%)", fontsize=8)
    ax.xaxis.set_label_coords(0.37, -0.115)
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_bounds(0, 100)
    fig.subplots_adjust(left=0.02, right=0.995, top=0.995, bottom=0.155)
    save(fig, "figure3.png")


def figure4(F):
    """The sample: Greek share at the crawl against the share on the second visit."""
    points = np.array([(float(r["stored_share"]), float(r["live_share"])) for r in F["sample"] if r["live_share"] != ""])
    assert len(points) == F["sample_measurable"]
    passes = points[:, 1] >= 0.5
    fig, ax = plt.subplots(figsize=(W, H))
    ax.plot([0.45, 1.0], [0.45, 1.0], color=AXIS, linewidth=0.8, zorder=1)
    ax.axhline(0.5, color=INK, linewidth=0.9, zorder=1)
    ax.scatter(points[passes, 0], points[passes, 1], s=7, color=BLUE, alpha=0.45, linewidths=0, zorder=2)
    ax.scatter(points[~passes, 0], points[~passes, 1], s=13, color=INK, linewidths=0, zorder=3)
    ax.text(0.985, 0.44, "rule: 0.5 or more", fontsize=7.5, color=INK, va="center", ha="right")
    ax.text(0.985, 0.075, "{} dark dots: pages that\nfail the rule on the second visit".format(int((~passes).sum())), fontsize=7.5, color=INK2, va="center", ha="right")
    ax.set_xlim(0.47, 1.012)
    ax.set_ylim(-0.03, 1.03)
    ax.set_xticks([0.5, 0.6, 0.7, 0.8, 0.9, 1.0])
    ax.set_xticklabels(["0.5", "0.6", "0.7", "0.8", "0.9", "1"], fontsize=7.5)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_yticklabels(["0", "0.25", "0.5", "0.75", "1"], fontsize=7.5)
    ax.grid(True)
    ax.tick_params(length=0)
    ax.set_xlabel("Greek share when the crawler visited", fontsize=8)
    ax.set_ylabel("Greek share on the second visit", fontsize=8)
    fig.subplots_adjust(left=0.14, right=0.985, top=0.975, bottom=0.165)
    save(fig, "figure4.png")


if __name__ == "__main__":
    facts = load()
    for draw in (figure1, figure2, figure3, figure4):
        draw(facts)
