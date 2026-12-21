"""Render aggregate GitHub statistics without requesting repository names or code."""
import json
import os
import subprocess
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path

QUERY = """
query($cursor: String, $personal: Boolean!) {
  viewer {
    login
    id
    contributionsCollection @include(if: $personal) {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 50, after: $cursor, affiliations: [OWNER, ORGANIZATION_MEMBER], isFork: false) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id
        owner { __typename }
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


DETAILS = """
query($repo: ID!, $user: ID!, $cursor: String) {
  node(id: $repo) {
    ... on Repository {
      stargazerCount
      forkCount
      defaultBranchRef {
        target { ... on Commit {
          history { totalCount }
          mine: history(author: {id: $user}) { totalCount }
        } }
      }
      issues { totalCount }
      authored: issues(filterBy: {createdBy: "ruoye-ruolan"}) { totalCount }
      pullRequests(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          author { login }
          merged
          reviews(author: "ruoye-ruolan", states: [APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED]) {
            totalCount
          }
        }
      }
    }
  }
}
"""


def fetch(query, env, cursor=None, **variables):
    cmd = ['gh', 'api', 'graphql', '-f', 'query=' + query]
    for key, value in variables.items():
        cmd.extend(['-F', f'{key}={value}'])
    if cursor:
        cmd.extend(['-f', 'cursor=' + cursor])
    result = subprocess.run(cmd, capture_output=True, env=env)
    if result.returncode or json.loads(result.stdout).get('errors'):
        raise RuntimeError('GitHub query failed. Check token expiry, Contents, Issues and Pull requests read access.')
    return json.loads(result.stdout)['data']


def details(repo_id, user_id, env):
    counts = Counter(repos=1)
    cursor = None
    while True:
        repo = fetch(DETAILS, env, cursor, repo=repo_id, user=user_id)['node']
        if not cursor:
            counts.update(stars=repo['stargazerCount'], forks=repo['forkCount'],
                          issues=repo['issues']['totalCount'], mine_issues=repo['authored']['totalCount'])
            if repo['defaultBranchRef']:
                head = repo['defaultBranchRef']['target']
                counts.update(commits=head['history']['totalCount'], mine_commits=head['mine']['totalCount'])
        prs = repo['pullRequests']
        for pr in prs['nodes']:
            counts['prs'] += 1
            counts['reviews'] += pr['reviews']['totalCount']
            if (pr['author'] or {}).get('login') == 'ruoye-ruolan':
                counts['mine_prs'] += 1
                counts['merged'] += int(pr['merged'])
        if not prs['pageInfo']['hasNextPage']:
            return counts
        cursor = prs['pageInfo']['endCursor']


def organization_repos(env):
    """List repos directly when GraphQL cannot enumerate organization memberships."""
    result = subprocess.run(
        ['gh', 'api', '--paginate', '--jq',
         '.[] | select(.fork == false and .owner.type == "Organization") | .node_id',
         'user/repos?per_page=100&affiliation=organization_member'],
        env=env, capture_output=True)
    if result.returncode:
        raise RuntimeError('Organization repository listing failed.')
    for node_id in result.stdout.decode().splitlines():
        data = fetch("""
            query($repo: ID!) {
              node(id: $repo) {
                ... on Repository {
                  id isPrivate owner { __typename }
                  languages(first: 100, orderBy: {field: SIZE, direction: DESC}) {
                    totalSize edges { size node { name } }
                  }
                }
              }
            }
        """, env, repo=node_id)
        yield data['node']


def collect(personal, token=None, direct=False):
    # Only count one owner type per pass, even if both tokens see the same repos.
    env = os.environ.copy()
    if token:
        env['GH_TOKEN'] = token
    owner_type = 'User' if personal else 'Organization'
    sizes = Counter()
    private_bytes = 0
    ids = set()
    cursor = None
    while True:
        viewer = fetch(QUERY, env, cursor, personal=str(personal).lower())['viewer']
        if viewer['login'] != 'ruoye-ruolan':
            raise RuntimeError('Check the token account.')
        repos = viewer['repositories']
        nodes = organization_repos(env) if direct else repos['nodes']
        for repo in nodes:
            if repo['owner']['__typename'] != owner_type:
                continue
            ids.add(repo['id'])
            languages = repo['languages']
            if repo['isPrivate']:
                private_bytes += languages['totalSize']
            for edge in languages['edges']:
                sizes[edge['node']['name']] += edge['size']
            # Any languages beyond the first 100 still count toward the total.
            sizes['Other'] += languages['totalSize'] - sum(e['size'] for e in languages['edges'])
        if direct or not repos['pageInfo']['hasNextPage']:
            break
        cursor = repos['pageInfo']['endCursor']
    if personal and not private_bytes:
        raise SystemExit('No private language data found. Check token repository selection.')
    if not personal and not private_bytes:
        if not direct:
            return collect(False, token, direct=True)
        raise RuntimeError('No private organization data. Check organization token approval and repository selection.')
    calendar = viewer['contributionsCollection']['contributionCalendar'] if personal else None
    return calendar, sizes, [(key, viewer["id"], env) for key in sorted(ids)]


def render(calendar, sizes, counts, dark):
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
    save('activity', 'Contribution calendar', items)

    if sizes is None:
        return
    total = sum(sizes.values())
    rows = [(name, size) for name, size in sizes.most_common() if name != 'Other'][:5]
    rest = total - sum(size for _, size in rows)
    if rest:
        rows.append(('Other', rest))
    items = [label(22, 63, 'Share of code by bytes', 13, muted)]
    offset = 22
    for i, (name, size) in enumerate(rows):
        x, y = 22 + (i % 2) * 186, 127 + (i // 2) * 32
        pct = 100 * size / total
        display = f'{pct:.1f}%' if pct >= 0.05 else '<0.1%'
        width = 356 * size / total
        items.append(rect(round(offset, 2), 79, round(width, 2), 13, colors[i], 0))
        offset += width
        items.extend([rect(x, y - 9, 9, 9, colors[i], 4.5),
                      label(x + 15, y, name if len(name) <= 12 else name[:11] + '…', 13),
                      label(x + 170, y, display, 13, muted, 400, 'end')])
    today = datetime.now(timezone.utc).date()
    items.append(label(22, 234, f'Personal + org · Excludes forks · {today}', 12, muted))
    save('languages', 'Languages', items)

    def metrics(name, title, key, scope, rows):
        items = [label(22, 80, f'{counts[key]:,}', 34, accent, 700),
                 label(378, 78, scope, 14, muted, 400, 'end'),
                 label(22, 104, 'Default branch commits', 13, muted),
                 rect(22, 120, 356, 1, border, 0)]
        for index, (caption, field) in enumerate(rows):
            x, y = 22 + index % 2 * 196, 151 + index // 2 * 38
            items.append(label(x, y, caption, 13, muted))
            items.append(label(x + 160, y, f'{counts[field]:,}', 16, fg, 700, 'end'))
        items.append(label(22, 234, f'All time · Excludes forks · {today}', 12, muted))
        save(name, title, items)

    metrics('contributions', 'My contributions', 'mine_commits', 'Personal + org', [
        ('PRs opened', 'mine_prs'), ('PRs merged', 'merged'),
        ('Issues opened', 'mine_issues'), ('Reviews', 'reviews'),
    ])
    metrics('repositories', 'All contributors', 'commits', f"{counts['repos']} repositories", [
        ('Pull requests', 'prs'), ('Issues', 'issues'), ('Stars', 'stars'), ('Forks received', 'forks'),
    ])


if __name__ == '__main__':
    counts = Counter()
    calendar, sizes, personal_repos = collect(personal=True)
    token = os.environ.get('ORG_SUMMARY_TOKEN')
    try:
        _, org, org_repos = collect(personal=False, token=token)
        sizes.update(org)
        for args in personal_repos + org_repos:
            counts.update(details(*args))
        print('Combined personal and organization statistics.')
    except RuntimeError as error:
        # Keep the last complete snapshots instead of publishing partial totals.
        if not all(Path(f'assets/{name}-{t}.svg').exists() for t in ('dark', 'light')
                   for name in ('languages', 'contributions', 'repositories')):
            raise
        print(f'::warning::{error} Retaining the last complete repository statistics.')
        sizes = None
    for dark in (False, True):
        render(calendar, sizes, counts, dark)
