"""Render aggregate GitHub statistics without requesting repository names or code."""
import json
import subprocess
from collections import Counter
from html import escape
from pathlib import Path

QUERY = """
query($cursor: String) {
  viewer {
    login
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 50, after: $cursor, ownerAffiliations: [OWNER], isFork: false) {
      pageInfo { hasNextPage endCursor }
      nodes {
        isPrivate
        languages(first: 100, orderBy: {field: SIZE, direction: DESC}) {
          totalSize
          edges { size node { name } }
        }
      }
    }
  }
}
"""


def collect():
    sizes = Counter()
    private_bytes = 0
    cursor = None
    while True:
        cmd = ['gh', 'api', 'graphql', '-f', 'query=' + QUERY]
        if cursor:
            cmd.extend(['-f', 'cursor=' + cursor])
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode:
            raise SystemExit('GitHub query failed. Check token expiry and repository access.')
        data = json.loads(result.stdout)
        if data.get('errors') or data['data']['viewer']['login'] != 'ruoye-ruolan':
            raise SystemExit('Check the token account and permissions.')
        viewer = data['data']['viewer']
        repos = viewer['repositories']
        for repo in repos['nodes']:
            languages = repo['languages']
            if repo['isPrivate']:
                private_bytes += languages['totalSize']
            for edge in languages['edges']:
                sizes[edge['node']['name']] += edge['size']
            # Any languages beyond the first 100 still count toward the total.
            sizes['Other'] += languages['totalSize'] - sum(e['size'] for e in languages['edges'])
        if not repos['pageInfo']['hasNextPage']:
            break
        cursor = repos['pageInfo']['endCursor']
    if not private_bytes:
        raise SystemExit('No private language data found. Check token repository selection.')
    return viewer['contributionsCollection']['contributionCalendar'], sizes


def render(calendar, sizes, dark):
    theme = 'dark' if dark else 'light'
    bg, border, fg, muted, accent = (
        ('#101b30', '#30415e', '#f2f5ff', '#b2c4df', '#ffbd96') if dark else
        ('#f8faff', '#d6dfed', '#142849', '#49617f', '#a74723'))
    heat = [border, '#8398bf', '#6988ce', '#ae779e', '#ed946b']
    colors = ['#ed946b', '#6988ce', '#ae779e', '#47a49a', '#d3a147', '#8398bf']

    def label(x, y, text, size=13, color=fg, weight=400, anchor='start'):
        return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
                f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(text))}</text>')

    def rect(x, y, w, h, fill, radius=1):
        return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}"/>'

    def save(name, title, items):
        svg = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="254" '
            'viewBox="0 0 400 254" font-family="DejaVu Sans,sans-serif" role="img">',
            f'<title>{title}</title>',
            f'<rect x=".5" y=".5" width="399" height="253" rx="15" fill="{bg}" stroke="{border}"/>',
            label(22, 34, title, 18, fg, 700), *items, '</svg>'
        ]
        Path(f'assets/{name}-{theme}.svg').write_text('\n'.join(svg) + '\n')

    weeks = calendar['weeks']
    start = weeks[0]["contributionDays"][0]["date"]
    end = weeks[-1]["contributionDays"][-1]["date"]
    days = [d['contributionCount'] for w in weeks for d in w['contributionDays']]
    total = calendar['totalContributions']
    if not total or sum(days) != total:
        raise SystemExit('Incomplete contribution calendar.')
    items = [label(22, 80, f'{total:,}', 34, accent, 700),
             label(378, 78, f'{sum(n > 0 for n in days)} active days', 15, muted, 400, 'end'),
             label(22, 104, 'Contributions over the past year', 13, muted)]
    step = min(6.7, 356 / len(weeks))
    for x, week in enumerate(weeks):
        for y, day in enumerate(week['contributionDays']):
            n = day['contributionCount']
            level = sum(n >= threshold for threshold in (1, 5, 10, 20))
            items.append(rect(round(22 + x * step, 2), 127 + y * 7, 5.4, 5.6, heat[level]))
    items.append(label(22, 207, '0', 12, muted))
    for i, color in enumerate(heat):
        items.append(rect(37 + i * 13, 197, 10, 10, color, 2))
    items.extend([label(108, 207, '20+ per day', 12, muted),
                  label(22, 234, f'{start} – {end}', 12, muted)])
    save('activity', 'GitHub activity', items)

    total = sum(sizes.values())
    sizes.pop('Other', None)
    rows = sizes.most_common(5)
    rest = total - sum(size for _, size in rows)
    if rest:
        rows.append(('Other', rest))
    items = []
    for i, (name, size) in enumerate(rows):
        y = 65 + i * 27
        pct = 100 * size / total
        display = f'{pct:.1f}%' if pct >= 0.05 else '<0.1%'
        items.extend([label(22, y, name if len(name) <= 16 else name[:15] + '…'),
                      rect(158, y - 9, 154, 8, border, 4),
                      rect(158, y - 9, max(2, round(1.54 * pct, 2)), 8, colors[i], 4),
                      label(378, y, display, 13, fg, 400, 'end')])
    items.append(label(22, 234, 'By bytes · Public & private repos · Excludes forks', 12, muted))
    save('languages', 'Languages', items)


if __name__ == '__main__':
    calendar, sizes = collect()
    for dark in (False, True):
        render(calendar, sizes, dark)
