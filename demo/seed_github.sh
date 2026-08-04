#!/usr/bin/env bash
# OPTIONAL: seed the demo as a real GitHub repository with real PRs + issues,
# so the agent can be demoed posting live PR comments and running as an Action.
#
# The fixture mode (release-assistant demo) needs none of this — use this only
# for the "live on GitHub" part of the presentation.
#
# Requires: gh CLI, authenticated (gh auth login). Creates a PUBLIC repo.
# Usage: ./demo/seed_github.sh <github-user-or-org> [repo-name]

set -euo pipefail

OWNER="${1:?usage: seed_github.sh <owner> [repo-name]}"
REPO_NAME="${2:-mini-shop-demo}"
FULL="$OWNER/$REPO_NAME"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"

echo "==> creating $FULL from demo/repo"
cp -r "$HERE/repo/." "$WORK"
cd "$WORK"
git init -q -b main
git add -A && git commit -qm "mini-shop: initial import"
gh repo create "$FULL" --public --source . --push

for dir in "$HERE"/fixtures/pr-*/; do
  n="$(basename "$dir" | cut -d- -f2)"
  title="$(python3 -c "import yaml,sys;print(yaml.safe_load(open('$dir/meta.yaml'))['title'])")"
  body="$(python3 -c "import yaml,sys;print(yaml.safe_load(open('$dir/meta.yaml'))['description'])")"
  tid="$(python3 -c "import yaml;m=yaml.safe_load(open('$dir/meta.yaml'));print((m.get('ticket') or {}).get('id',''))")"

  issue_ref=""
  if [ -n "$tid" ]; then
    ttitle="$(python3 -c "import yaml;print(yaml.safe_load(open('$dir/meta.yaml'))['ticket']['title'])")"
    tbody="$(python3 -c "import yaml;print(yaml.safe_load(open('$dir/meta.yaml'))['ticket']['body'])")"
    issue_url="$(gh issue create --repo "$FULL" --title "[$tid] $ttitle" --body "$tbody")"
    issue_ref="Closes #${issue_url##*/}"
  fi

  echo "==> PR $n: $title"
  git checkout -q main && git checkout -qb "pr-$n"
  cp -r "$dir/after/." .
  git add -A && git commit -qm "$title"
  git push -qu origin "pr-$n"
  gh pr create --repo "$FULL" --title "$title" --body "$body"$'\n\n'"$issue_ref" --base main --head "pr-$n"
done

echo
echo "Done: https://github.com/$FULL/pulls"
echo "Analyze one:  release-assistant analyze $FULL 1 --post"
echo "Enable the Action: copy .github/workflows/release-assistant.yml into the repo,"
echo "add a GEMINI_API_KEY secret, and change the install line to:"
echo '  pip install "git+https://github.com/jayshukla007/release-assistant.git"'
