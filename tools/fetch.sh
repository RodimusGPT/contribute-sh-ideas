#!/bin/sh
# Fetch what the board needs from GitHub into a data directory.
#
# Usage: sh tools/fetch.sh OWNER/REPO [DATA_DIR]
#
# Needs the GitHub CLI (gh), signed in, and jq. It only reads: nothing on GitHub changes.
#
# DATA_DIR/fetched.json is written last. tools/board.py counts nothing without it,
# so a fetch that stops half way can never decide a pick.
set -eu

repo=${1:?usage: sh tools/fetch.sh OWNER/REPO [DATA_DIR]}
data=${2:-data}

rm -f "$data/fetched.json"
rm -rf "$data/reactions" "$data/comments"
mkdir -p "$data/reactions" "$data/comments"

# Fetch every page of a list endpoint into one JSON array.
fetch_all() {
  path=$1
  out=$2
  case "$path" in
    *\?*) sep='&' ;;
    *) sep='?' ;;
  esac
  page=1
  printf '[]' > "$out"
  while :; do
    gh api "${path}${sep}per_page=100&page=${page}" > "$out.page"
    count=$(jq 'length' "$out.page")
    jq -s 'add' "$out" "$out.page" > "$out.next"
    mv "$out.next" "$out"
    rm -f "$out.page"
    if [ "$count" -lt 100 ]; then
      break
    fi
    page=$((page + 1))
  done
}

fetch_all "repos/$repo/issues?state=open&labels=idea" "$data/ideas.json"

for number in $(jq -r '.[] | select(has("pull_request") | not) | .number' "$data/ideas.json"); do
  fetch_all "repos/$repo/issues/$number/reactions" "$data/reactions/$number.json"
  fetch_all "repos/$repo/issues/$number/comments" "$data/comments/$number.json"
done

jq -n \
  --arg repo "$repo" \
  --arg finished_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --argjson issues "$(jq 'length' "$data/ideas.json")" \
  '{repo: $repo, finished_at: $finished_at, issues: $issues}' > "$data/fetched.json"

echo "Fetched $(jq 'length' "$data/ideas.json") open idea(s) from $repo into $data"
