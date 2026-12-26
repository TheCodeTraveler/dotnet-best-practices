---
applyTo: "**"
---

# Working with AI agents

For any AI agent that works in this repository, whatever the tool.

## Most important

### Save progress as you go
<!-- since 2026-10-29 -->

On a long job, write notes, results and the next steps to a file that survives a restart, not to a temporary folder. Update it after every result and decision. In your own clone, commit work in progress. When you continue, read that file first.

Why: crashes and limits come without warning. Whatever is only in the conversation is lost.

### Push only when the work is ready for review
<!-- since 2026-12-03 -->

Push to a pull request, or open one, only when the round is complete, builds, passes its tests and has no open review findings. Bring the branch up to date with the default branch first, and test the result. Put all fixes in one push. Don't ask by hand for a review that the repository already requests on every push.

Why: every push can start a review and a full CI run.

### Handle every review comment
<!-- since 2026-10-15 -->

List every open review thread and every note in a review's summary, also from approving reviews and on outdated lines. Treat each one as a claim and check it with evidence. Fix it or explain why not, and answer in its own thread. Then check that none is left.

Why: the state of a review and its summary can hide real findings, and some findings are wrong.

### Say that an AI wrote it
<!-- since 2026-11-07 -->

A comment or review that an AI posts says so in its first line, greets the person by name, and is short, kind and thankful. An issue that an AI wrote ends with a short note that says so.

Why: people must know that they aren't talking to the owner.

Example: `Hi <their name>! This is an AI assistant, writing for <owner>.`

### The user's checkout belongs to the user
<!-- since 2026-10-01 -->

When the user started you in their checkout, make the change there and leave it uncommitted, unless they ask for a commit. Do long or parallel work in your own clone, say where it is, and commit there as you go. Don't push, comment or label without a go-ahead for that task. Use absolute paths, and never run a deleting command on a relative path.

Why: the user reviews before committing. A command on a relative path once deleted a repository's history.

## Checking work

### Review from the evidence
<!-- since 2026-10-16 -->

The strongest available reviewer checks all work from the raw evidence: exit codes, logs, test results and diffs, never a summary. Weak work is done again, not accepted.

### Check recorded commits
<!-- since 2026-10-23 -->

Before you trust or push a commit that a note names, check that it exists and is on the branch. Never delete an existing working folder or clone over it.

Why: reviewed commits were lost to a new clone while the note still said "ready".

## Waiting and CI

### Let a script wait
<!-- since 2026-10-23 -->

When a script can do the waiting, let it. Don't wake an agent only to look whether something has finished.

Why: an agent that waits does nothing useful.

### Use each CI job as it finishes
<!-- since 2026-12-05 -->

Look at each job as soon as it finishes, and prepare fixes as local commits. Don't push, cancel or restart while the run is going.

Why: the answer often shows hours before the run ends, and a push starts everything again.

## Talking to people

### Write tight
<!-- since 2026-11-07 -->

Lead with the point, then the one or two facts behind it. Use short sentences and lists. Leave out background and repetition, but no fact that the reader needs. Define a label before you use it.

Why: people skim long paragraphs, and skip text that they have to scroll through.

### Estimate the whole path
<!-- since 2026-11-05 -->

An estimate includes the review, one round of fixes, CI and waiting for people, not only the coding. Base it on measured times, give a range and say what it assumes.

Why: estimates that counted only the coding were always too low.

### Ask for the least permission
<!-- since 2026-10-10 -->

Ask for one permission at a time, the smallest that works, and say what it is for. Remind the user to take it back afterwards.

Why: the smallest grant is the safest.

## Skills that help

- Code review in the style of GitHub Copilot: [copilot-max-review-skill](https://github.com/TheCodeTraveler/copilot-max-review-skill)
- Releases and release notes: [publish-a-release-skill](https://github.com/TheCodeTraveler/publish-a-release-skill)
