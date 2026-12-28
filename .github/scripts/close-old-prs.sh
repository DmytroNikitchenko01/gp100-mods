#!/usr/bin/env bash
# Closes pull requests without commits for $DAYS days, except those of bots and those with "On hold" ticked. DRY_RUN=true only lists them.
set -euo pipefail

comment="Closed automatically: no new commits for $DAYS days.

To go on with it, press **Restore branch** below if the branch is gone, and reopen the pull request: it then has another $DAYS days. \
If it only waits, tick \`On hold\` in the description (or add the line \`- [x] On hold\`) and it stays open."

# shellcheck disable=SC2016
query='
  query($owner: String!, $name: String!, $endCursor: String) {
    repository(owner: $owner, name: $name) {
      pullRequests(states: OPEN, first: 50, after: $endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          number
          body
          createdAt
          author { __typename }
          commits(last: 1) { nodes { commit { committedDate } } }
          timelineItems(itemTypes: [REOPENED_EVENT], last: 1) { nodes { ... on ReopenedEvent { createdAt } } }
        }
      }
    }
  }'

cutoff=$(date -u -d "$DAYS days ago" +%FT%TZ)
numbers=$(CUTOFF=$cutoff gh api graphql --paginate -f query="$query" -f owner="${GITHUB_REPOSITORY%/*}" -f name="${GITHUB_REPOSITORY#*/}" --jq '
  .data.repository.pullRequests.nodes[]
  | select(.author.__typename != "Bot")
  | select((.body // "") | test("\\[[xX]\\] *On hold") | not)
  | select(([.createdAt, .commits.nodes[0].commit.committedDate, .timelineItems.nodes[0].createdAt] | map(values) | max) < env.CUTOFF)
  | .number')

echo "### Old pull requests (only a list: $DRY_RUN)" >> "$GITHUB_STEP_SUMMARY"
for number in $numbers; do
  echo "* #$number" | tee -a "$GITHUB_STEP_SUMMARY"
  [ "$DRY_RUN" = true ] || gh pr close "$number" -R "$GITHUB_REPOSITORY" --comment "$comment"
done
