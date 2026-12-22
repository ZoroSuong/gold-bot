#!/usr/bin/env bash
# Commits and pushes this run's results. If the PC pushed meanwhile, this run's version wins.
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
git diff --cached --quiet || git commit -q -m "Update paper accounts"
for attempt in 1 2 3; do
  git pull -q --rebase -X theirs && git push -q && exit 0
  git rebase --abort 2>/dev/null
  sleep $((attempt * 3))
done
exit 1
