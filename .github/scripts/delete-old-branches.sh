#!/usr/bin/env bash
# Deletes branches that are in the default branch or had no commits for $DAYS days. Kept: protected ones and those with an open pull request, here or
# in the repository this one was forked from. DRY_RUN=true only lists them. To bring one back: git push origin COMMIT:refs/heads/NAME
set -euo pipefail

repo=$(gh api "repos/$GITHUB_REPOSITORY")
default=$(jq -r .default_branch <<< "$repo")
parent=$(jq -r '.parent.full_name // empty' <<< "$repo")
cutoff=$(date -u -d "$DAYS days ago" +%s)

keep=$(gh api --paginate "repos/$GITHUB_REPOSITORY/branches?protected=true&per_page=100" --jq '.[].name')
for where in "$GITHUB_REPOSITORY" $parent; do
  keep+=$'\n'$(REPO=$GITHUB_REPOSITORY gh api --paginate "repos/$where/pulls?state=open&per_page=100" \
    --jq '.[] | .head, .base | select(.repo.full_name == env.REPO) | .ref')
done

old=()
echo "### Old branches (only a list: $DRY_RUN)" >> "$GITHUB_STEP_SUMMARY"
while read -r branch commit date; do
  if [ "$branch" = HEAD ] || [ "$branch" = "$default" ] || grep -qxF -- "$branch" <<< "$keep"; then
    continue
  elif git merge-base --is-ancestor "$commit" "origin/$default"; then
    why="in $default"
  elif [ "$date" -lt "$cutoff" ]; then
    why="no commits for $DAYS days"
  else
    continue
  fi
  old+=("$branch")
  echo "* $branch $commit ($why)" | tee -a "$GITHUB_STEP_SUMMARY"
done < <(git for-each-ref --format='%(refname:lstrip=3) %(objectname) %(committerdate:unix)' refs/remotes/origin)

if [ "$DRY_RUN" != true ] && [ ${#old[@]} -gt 0 ]; then
  git push origin --delete "${old[@]}"
fi
