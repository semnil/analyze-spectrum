#!/usr/bin/env bash
# Checks that dependabot-auto-merge.yml reports `auto-merge` on every pull request: only pull_request starts it, the
# job has no condition of its own, its steps alone are limited to pull requests dependabot[bot] opened, and a failure of
# the metadata step lets the job go on to the deciding step, and the runs for one pull request share a concurrency
# group that queues its waiting runs (`queue: max`); the workflow itself has no group. Then runs the step that
# decides, against a fake gh, for
# each outcome of the metadata step, package ecosystem and update type fetch-metadata can report and for the commits
# of the pull request (their authors, how many there are, whether the last is the head, who committed
# it and whether its signature is verified): which get auto-merge enabled (pinned to the head commit), which get an
# earlier auto-merge turned off, that a run whose head is no longer the head of the pull request changes nothing, and
# that a failure to read the commits, the head or the auto-merge state fails the step. The
# fake gh answers the commits query by running its --jq expression with jq on a commits document of the case, and the
# REST commit list with the same commits in the shape the pulls API returns.
# A gh call that fails is made again after a ten-second wait, which a fake sleep records in place of waiting, and the
# step fails on a call whose third attempt failed; what a failed attempt printed does not reach the decision.
# An attempt to turn auto-merge off after a wait follows a fresh read of the head and of auto-merge.
# WORKFLOW_FILE selects the workflow under test (relative to the repository root, or absolute).
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
workflow="${WORKFLOW_FILE:-.github/workflows/dependabot-auto-merge.yml}"
case "$workflow" in
  /*) workflow_path="$workflow" ;;
  *) workflow_path="$root/$workflow" ;;
esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
count=0
failures=0

# expect <name> <actual> <expected>
expect() {
  count=$((count + 1))
  if [ "$2" = "$3" ]; then
    echo "ok   $1"
  else
    failures=$((failures + 1))
    echo "FAIL $1: expected $3, got $2"
  fi
}

expect "only pull_request starts the job" "$(yq -o=json -I=0 '.on | keys' "$workflow_path")" '["pull_request"]'
expect "the job has no condition of its own" "$(yq '.jobs."auto-merge" | has("if")' "$workflow_path")" false
expect "every step runs for dependabot[bot] only" \
  "$(yq '[.jobs."auto-merge".steps[].if] | unique | .[]' "$workflow_path")" \
  "github.event.pull_request.user.login == 'dependabot[bot]'"
expect "two steps" "$(yq '.jobs."auto-merge".steps | length' "$workflow_path")" 2
decide='.jobs."auto-merge".steps[] | select(has("run"))'
expect "the deciding step reads the ecosystem from fetch-metadata" "$(yq "${decide} | .env.ECOSYSTEM" "$workflow_path")" \
  '${{ steps.metadata.outputs.package-ecosystem }}'
expect "the deciding step reads the update type from fetch-metadata" "$(yq "${decide} | .env.UPDATE_TYPE" "$workflow_path")" \
  '${{ steps.metadata.outputs.update-type }}'
# The deciding step runs after a failed metadata step only when that failure does not fail the job (dependabot-auto-merge.yml:49).
expect "a failed metadata step does not fail the job" "$(yq '.jobs."auto-merge".steps[0].continue-on-error' "$workflow_path")" true
expect "the deciding step reads the outcome of the metadata step" "$(yq "${decide} | .env.METADATA_OUTCOME" "$workflow_path")" \
  '${{ steps.metadata.outcome }}'
expect "the runs for one pull request share a concurrency group" "$(yq '.jobs."auto-merge".concurrency.group' "$workflow_path")" \
  'dependabot-auto-merge-${{ github.event.pull_request.number }}'
# The default queue keeps one waiting run and cancels it when another arrives (dependabot-auto-merge.yml:45).
expect "the concurrency group for the pull request queues its waiting runs" "$(yq '.jobs."auto-merge".concurrency.queue' "$workflow_path")" max
expect "no run for the pull request cancels the one in progress" "$(yq '.jobs."auto-merge".concurrency.cancel-in-progress' "$workflow_path")" null
# A group on the whole workflow would hold or cancel the job's runs whatever the job sets.
expect "the workflow has no concurrency group of its own" "$(yq 'has("concurrency")' "$workflow_path")" false

script=$(yq "${decide} | .run" "$workflow_path")
head=0123456789abcdef0123456789abcdef01234567
url=https://github.com/owner/repo/pull/7
other=fedcba9876543210fedcba9876543210fedcba98
# decision_case <name> <ecosystem> <update type> <commit authors: commits split by ";", the authors of a commit by ","|FAIL>
#   <auto-merge state gh reports: true|false|FAIL> <expected: enable|disable|none|fail>
#   [<the REST commit list: ok|FAIL> <signature of the commits: verified|unverified> <sha of the last commit: head|other>
#   <sha of the other commits: other|head> <committer of the commits: web-flow|another login>]
# In the REST commit list each commit's author is the first of its authors, the last commit carries the given sha and
# the others the other given one. METADATA_OUTCOME (default success) set before the call gives the outcome of the
# metadata step, CURRENT_HEAD (default the event's head) the head the pull request has now. FAILS, as <call>=<count>
# words (authors, api, view, enable, disable), makes the first <count> calls of that kind fail. The calls and the
# waits of the case are left in the file last_calls names and what the step printed in the file last_out names.
# HEAD_AFTER_WAIT, STATE_AFTER_WAIT and VIEW_FAIL_AFTER_WAIT=1 give the head, the auto-merge state and a failing read of
# them the pull request answers once the step has waited.
decision_case() {
  local name="$1" ecosystem="$2" update="$3" commits="$4" state="$5" expected="$6" rest="${7:-ok}"
  local signature="${8:-verified}" last="${9:-head}" first="${10:-other}" committer="${11:-web-flow}" dir out status got
  local current="${CURRENT_HEAD:-$head}" pair
  count=$((count + 1))
  dir="$work/case${count}"
  mkdir -p "$dir/bin" "$dir/fails"
  for pair in ${FAILS:-}; do echo "${pair#*=}" > "$dir/fails/${pair%%=*}"; done
  [ -z "${HEAD_AFTER_WAIT:-}" ] || echo "$HEAD_AFTER_WAIT" > "$dir/fails/after-head"
  [ -z "${STATE_AFTER_WAIT:-}" ] || echo "$STATE_AFTER_WAIT" > "$dir/fails/after-state"
  [ "${VIEW_FAIL_AFTER_WAIT:-0}" != 1 ] || : > "$dir/fails/after-view-fail"
  : > "$dir/calls"
  jq -n -c --arg c "$commits" \
    '{commits: ($c | if . == "" then [] else split(";") end | map({authors: (split(",") | map({login: .}))}))}' \
    > "$dir/commits.json"
  jq -c --arg last "$([ "$last" = head ] && echo "$head" || echo "$other")" \
    --arg first "$([ "$first" = head ] && echo "$head" || echo "$other")" \
    --argjson verified "$([ "$signature" = verified ] && echo true || echo false)" --arg committer "$committer" \
    '.commits | length as $n | to_entries | map({sha: (if .key == ($n - 1) then $last else $first end),
      author: {login: (.value.authors[0].login // null)}, committer: {login: $committer},
      commit: {verification: {verified: $verified}}})' \
    "$dir/commits.json" > "$dir/rest-commits.json"
  cat > "$dir/bin/gh" <<EOF
#!/usr/bin/env bash
echo "\$*" >> "$dir/calls"
kind=
[ "\$1" = api ] && kind=api
[ "\$1 \$2 \$5" = 'pr view commits' ] && kind=authors
[ "\$1 \$2 \$5" = 'pr view headRefOid,autoMergeRequest' ] && kind=view
[ "\$1 \$2 \$3" = 'pr merge --auto' ] && kind=enable
[ "\$1 \$2 \$3" = 'pr merge --disable-auto' ] && kind=disable
# A call of a kind fails while the count in fails/<kind> is above zero, the way gh fails on an error answer: the
# body on stdout, its reading of it on stderr.
left=\$(cat "$dir/fails/\$kind" 2>/dev/null || echo 0)
if [ "\$left" -gt 0 ]; then
  echo \$((left - 1)) > "$dir/fails/\$kind"
  echo '{"message":"Server Error"}'
  echo "stub gh: the \$kind call failed" >&2
  exit 1
fi
case "\$*" in
  "pr view ${url} --json headRefOid,autoMergeRequest --jq [.headRefOid, (.autoMergeRequest != null)] | @tsv")
    if [ "${state}" = FAIL ]; then echo "HTTP 502" >&2; exit 1; fi
    head_now="${current}"
    state_now="${state}"
    if [ -e "$dir/fails/waited" ]; then
      if [ -e "$dir/fails/after-view-fail" ]; then echo "HTTP 502" >&2; exit 1; fi
      [ -e "$dir/fails/after-head" ] && head_now=\$(cat "$dir/fails/after-head")
      [ -e "$dir/fails/after-state" ] && state_now=\$(cat "$dir/fails/after-state")
    fi
    printf '%s\t%s\n' "\$head_now" "\$state_now" ;;
  "pr view ${url} --json commits --jq "*)
    if [ "${commits}" = FAIL ]; then echo "HTTP 502" >&2; exit 1; fi
    jq -r "\$7" "$dir/commits.json" ;;
  "api repos/owner/repo/pulls/7/commits?per_page=100")
    if [ "${rest}" = FAIL ]; then echo "HTTP 502" >&2; exit 1; fi
    cat "$dir/rest-commits.json" ;;
  "pr merge --auto --merge --match-head-commit ${head} ${url}" | "pr merge --disable-auto ${url}") ;;
  *) echo "unexpected gh call: \$*" >&2; exit 2 ;;
esac
EOF
  # The waits the step asks for are recorded beside the gh calls and take no time.
  cat > "$dir/bin/sleep" <<EOF
#!/usr/bin/env bash
echo "sleep \$*" >> "$dir/calls"
: > "$dir/fails/waited"
EOF
  chmod +x "$dir/bin/gh" "$dir/bin/sleep"
  if out=$(PATH="$dir/bin:$PATH" GH_TOKEN=unused GITHUB_REPOSITORY=owner/repo PR_URL="$url" PR_NUMBER=7 \
    HEAD_SHA="$head" METADATA_OUTCOME="${METADATA_OUTCOME:-success}" ECOSYSTEM="$ecosystem" UPDATE_TYPE="$update" \
    bash -e -o pipefail -c "$script" 2>&1 < /dev/null | tee "$dir/out"); then status=0; else status=$?; fi
  last_calls="$dir/calls"
  last_out="$dir/out"
  if [ "$status" -ne 0 ]; then
    got=fail
  elif grep -qx "pr merge --auto --merge --match-head-commit ${head} ${url}" "$dir/calls"; then
    got=enable
  elif grep -qx "pr merge --disable-auto ${url}" "$dir/calls"; then
    got=disable
  else
    got=none
  fi
  if [ "$got" = "$expected" ]; then
    echo "ok   decision: ${name} (${expected})"
  else
    failures=$((failures + 1))
    echo "FAIL decision: ${name}: expected ${expected}, got ${got}"
    printf '%s\n' "$out" | tail -n 4 | sed 's/^/     /'
  fi
}
patch=version-update:semver-patch
minor=version-update:semver-minor
major=version-update:semver-major
bot='dependabot[bot]'
decision_case "a uv patch" uv "$patch" "$bot" false enable
decision_case "a uv minor" uv "$minor" "$bot" false enable
decision_case "a uv major" uv "$major" "$bot" false enable
decision_case "a uv update without a type" uv "" "$bot" false none
decision_case "a submodule update (fetch-metadata reports a commit change as major)" submodules "$major" "$bot" false enable
decision_case "a submodule update without a type" submodules "" "$bot" false enable
decision_case "a GitHub Action patch" github_actions "$patch" "$bot" false enable
decision_case "a GitHub Action minor" github_actions "$minor" "$bot" false enable
decision_case "a GitHub Action major" github_actions "$major" "$bot" false none
decision_case "a GitHub Action major after auto-merge was enabled" github_actions "$major" "$bot" true disable
decision_case "a GitHub Action update without a type" github_actions "" "$bot" true disable
decision_case "another ecosystem's patch" pip "$patch" "$bot" false none
decision_case "no ecosystem" "" "$patch" "$bot" true disable
decision_case "a GitHub Action major when the auto-merge state cannot be read" github_actions "$major" "$bot" FAIL fail
decision_case "an unexpected auto-merge state" github_actions "$major" "$bot" maybe fail
decision_case "a uv patch with two Dependabot commits" uv "$patch" "$bot;$bot" false none
decision_case "a uv patch with two Dependabot commits after auto-merge was enabled" uv "$patch" "$bot;$bot" true disable
decision_case "a uv patch with two Dependabot commits, the head listed first" uv "$patch" "$bot;$bot" true disable ok verified other head
decision_case "a uv major with a commit someone else wrote" uv "$major" "$bot;someone" false none
decision_case "a uv major with a commit someone else wrote after auto-merge was enabled" uv "$major" "$bot;someone" true disable
decision_case "a submodule update with a merge commit someone else made" submodules "$major" "$bot;someone,other" true disable
decision_case "a GitHub Action minor whose commit has a second author" github_actions "$minor" "$bot,someone" true disable
decision_case "a GitHub Action patch whose commit has an author without a GitHub login" github_actions "$patch" "$bot," true disable
decision_case "a uv patch with no commits" uv "$patch" "" true disable
decision_case "a uv patch when the commits cannot be read" uv "$patch" FAIL false fail
decision_case "a uv patch whose only commit is unverified" uv "$patch" "$bot" true disable ok unverified
decision_case "a GitHub Action patch whose Dependabot commit someone else amended and signed" github_actions "$patch" \
  "$bot" true disable ok verified head other someone
decision_case "a GitHub Action minor whose Dependabot commit is not the head" github_actions "$minor" "$bot" true disable ok verified other
decision_case "a submodule update when the REST commit list cannot be read" submodules "$major" "$bot" false fail FAIL
METADATA_OUTCOME=failure decision_case "a failed metadata step after auto-merge was enabled" "" "" "$bot" true disable
METADATA_OUTCOME=failure decision_case "a failed metadata step" "" "" "$bot" false none
METADATA_OUTCOME=failure decision_case "a failed metadata step with a uv patch left" uv "$patch" "$bot" true disable
METADATA_OUTCOME=failure CURRENT_HEAD=$other decision_case "a failed metadata step for an older head" "" "" "$bot" true none
CURRENT_HEAD=$other decision_case "a uv patch for an older head, the newer head a Dependabot commit" uv "$patch" "$bot" true none ok verified other
CURRENT_HEAD=$other decision_case "a GitHub Action major for an older head" github_actions "$major" "$bot" true none
CURRENT_HEAD=unreadable decision_case "a GitHub Action major when the head cannot be read" github_actions "$major" "$bot" true fail

# calls <name> <the gh calls and the waits of the last decision_case, in order...>
calls() {
  local name="$1"
  shift
  expect "calls: ${name}" "$(paste -sd'|' - < "$last_calls")" "$(printf '%s\n' "$@" | paste -sd'|' -)"
}
authors="pr view ${url} --json commits --jq "'[.commits[].authors[].login] | unique | join(" ")'
api="api repos/owner/repo/pulls/7/commits?per_page=100"
enable="pr merge --auto --merge --match-head-commit ${head} ${url}"
view="pr view ${url} --json headRefOid,autoMergeRequest --jq [.headRefOid, (.autoMergeRequest != null)] | @tsv"
disable="pr merge --disable-auto ${url}"
wait='sleep 10'
# Each of the five gh calls is made again at its own place in the step, so each has its own rows.
FAILS=authors=1 decision_case "a uv patch when the commits query fails once" uv "$patch" "$bot" false enable
calls "the commits query is made again" "$authors" "$wait" "$authors" "$api" "$enable"
FAILS=api=1 decision_case "a uv patch when the REST commit list fails once" uv "$patch" "$bot" false enable
calls "the REST commit list is read again" "$authors" "$api" "$wait" "$api" "$enable"
FAILS=enable=1 decision_case "a uv patch when enabling fails once" uv "$patch" "$bot" false enable
calls "enabling is tried again" "$authors" "$api" "$enable" "$wait" "$enable"
expect "the failed attempt is named" "$(grep -c '^::warning::attempt 1 of 3 failed' "$last_out")" 1
FAILS=enable=2 decision_case "a uv patch when enabling fails twice" uv "$patch" "$bot" false enable
calls "enabling is tried a third time" "$authors" "$api" "$enable" "$wait" "$enable" "$wait" "$enable"
expect "the second failed attempt is named" "$(grep -c '^::warning::attempt 2 of 3 failed' "$last_out")" 1
expect "nothing but the warnings and the errors of gh is printed" \
  "$(grep -c -v -e '^::warning::attempt' -e '^stub gh: ' "$last_out")" 0
FAILS=view=1 decision_case "a GitHub Action major after auto-merge was enabled when the state read fails once" \
  github_actions "$major" "$bot" true disable
calls "the auto-merge state is read again" "$view" "$wait" "$view" "$disable"
FAILS=disable=1 decision_case "a GitHub Action major after auto-merge was enabled when disabling fails once" \
  github_actions "$major" "$bot" true disable
calls "disabling is tried again" "$view" "$disable" "$wait" "$view" "$disable"
FAILS=enable=9 decision_case "a uv patch when enabling fails every time" uv "$patch" "$bot" false fail
calls "enabling stops after the third attempt" "$authors" "$api" "$enable" "$wait" "$enable" "$wait" "$enable"
FAILS=disable=9 decision_case "a GitHub Action major after auto-merge was enabled when disabling fails every time" \
  github_actions "$major" "$bot" true fail
calls "disabling stops after the third attempt" "$view" "$disable" "$wait" "$view" "$disable" "$wait" "$view" "$disable"
FAILS='authors=1 api=1 view=1' decision_case "a uv major with a commit someone else wrote when each read fails once" \
  uv "$major" "$bot;someone" true disable
calls "each read is made again and the attempt that succeeded decides" \
  "$authors" "$wait" "$authors" "$api" "$wait" "$api" "$view" "$wait" "$view" "$disable"

# An attempt to turn auto-merge off after a wait follows a fresh read of the head and of auto-merge.
FAILS=disable=2 decision_case "a GitHub Action major after auto-merge was enabled when disabling fails twice" \
  github_actions "$major" "$bot" true disable
calls "disabling is tried a third time, each attempt behind a read" \
  "$view" "$disable" "$wait" "$view" "$disable" "$wait" "$view" "$disable"
expect "nothing but the warnings and the errors of gh is printed when disabling fails twice" \
  "$(grep -c -v -e '^::warning::attempt' -e '^stub gh: ' "$last_out")" 0
FAILS=disable=1 HEAD_AFTER_WAIT=$other decision_case "a failed disabling when the head moves during the wait" \
  github_actions "$major" "$bot" true disable
calls "disabling is not tried again for a newer head" "$view" "$disable" "$wait" "$view"
expect "the newer head is named" "$(grep -c "^::notice::the head of the pull request is now $other" "$last_out")" 1
FAILS=disable=1 STATE_AFTER_WAIT=false decision_case "a failed disabling when auto-merge is off after the wait" \
  github_actions "$major" "$bot" true disable
calls "disabling is not tried again when auto-merge is off" "$view" "$disable" "$wait" "$view"
FAILS=disable=1 VIEW_FAIL_AFTER_WAIT=1 decision_case "a failed disabling when the state cannot be read after the wait" \
  github_actions "$major" "$bot" true fail
calls "disabling is not tried again when the read fails" \
  "$view" "$disable" "$wait" "$view" "$wait" "$view" "$wait" "$view"
FAILS=disable=1 STATE_AFTER_WAIT=maybe decision_case "a failed disabling when the state is unexpected after the wait" \
  github_actions "$major" "$bot" true fail
calls "disabling is not tried again when the state is unexpected" "$view" "$disable" "$wait" "$view"

echo "${count} cases, ${failures} failed"
if [ "$failures" -ne 0 ]; then
  exit 1
fi
