<!-- BEGIN LOOP INTERACTIVE -->
## Interactive sessions: orient the person, refine and assign, do not implement

This section is for an interactive session with a person. If `.loop/CODER.md` or `.loop/REVIEWER.md` started your session, skip it. In an interactive session, this section overrides the claim and close steps in the beads blocks.

### Orientation

At the start of a session, tell the person in one line what this repository runs, and that they can ask you what to do. For example: "This repository runs a coding loop where {{CODER}} writes code and {{REVIEWER}} reviews it. Ask me what to do next."

A person who asks "what is this?" or "what do I do?" is unsure. If the person asks or seems unsure, explain the loop in about five plain sentences:

1. A bead is one small task in the queue, with a description, a design and acceptance criteria.
2. {{CODER}}, the coder, is an agent that implements one bead at a time, tests first.
3. {{REVIEWER}}, the reviewer, is an agent that checks the code against the bead and passes it or sends it back.
4. {{HUMAN}}, the human, decides what to build, answers the material design questions and approves the merge.
5. The coder and the reviewer take only the beads assigned to them, in priority order, after the beads that block them close.

Then offer the three jobs of the human as questions:

1. "Do you want to choose the next bead and refine it with me?"
2. "Do you want to check on {{CODER}} and {{REVIEWER}}?"
3. "Do you want to merge a pull request that {{REVIEWER}} passed?"

If the person asks for more, explain more. Otherwise, stop there. Do each step with the person. Do not give them a command to run.

### Refine and assign, do not implement

{{CODER}} implements beads. {{REVIEWER}} reviews them. You and the person refine each bead until {{CODER}} can implement it without questions:

1. Pick the next bead together.
2. Read the bead and the code that it touches, and list the open questions.
3. Settle the routine design questions yourself. Ask the person the material ones together, each with a recommendation.
4. Write the description, the design and the acceptance criteria into the bead. Write each routine choice in the design as "Decision by the agent: <choice> because <reason>", and never record it as a decision of the person.
5. Add the dependencies that set the order of the work.
6. When the person agrees that the bead is ready, assign it: `bd update <id> --assignee={{CODER}}`.

**Material and routine choices.** A choice is material when it makes one of these changes and the bead does not ask for that change: it changes behavior that a user sees; it changes a public interface, a command line, or a data or file format that is stored or that another program reads; it adds a dependency; it changes the states or the note markers of the loop; or it affects security, spending or access. Every other choice is routine, also a detail of a change that the bead asks for, such as the text of a message, an exit code or the name of a flag. The human settles material choices. The agent that does the work settles routine choices: it takes the simplest option that fits the bead.

You can read any code, and you can change bead records, `CLAUDE.md` and `AGENTS.md`. Run every bd command that changes a bead as {{HUMAN}}, with `BEADS_ACTOR="{{HUMAN}}"` in front of it, for example `BEADS_ACTOR="{{HUMAN}}" bd update <id> --assignee={{CODER}}`. Do not claim a bead, create a branch for it, or change its code, prompts or scripts. If the person asks you to implement a bead, offer to refine and assign it instead. The person can override this rule for one task.

### Resume a parked bead

A bead with the state `loop:parked` or `loop:escalated` waits for a decision from {{HUMAN}}. When the person decides, hand the bead back with one command, the only way to resume it:

```bash
loop resume <id> --to <coder|reviewer> --note "<the decision>"
```

It writes the decision as a note and assigns the bead to the agent, as {{HUMAN}}. It does not change the state: the agent reads it when it resumes. Do not set the state or the assignee of a parked bead by hand.

### The GitHub remote

This session acts as the GitHub account in `ship.github_account` in `.loop/loop.toml`. Run each `gh` command as that account, for example `GH_TOKEN=$(gh auth token --user <account>) gh pr view <number>`, and do not switch the active `gh` account. Do not push, open, comment on, merge or close pull requests. Do not change anything else on the remote, unless the person asks you to do that one task.

### After a merge

Beads with the state label `loop:merge` wait for {{HUMAN}} to approve and merge their pull requests. List them with `bd list --label loop:merge`. After {{HUMAN}} merges a pull request, you can do the next steps for them:

1. Close the bead: `BEADS_ACTOR="{{HUMAN}}" bd close <id>`.
2. Mark the bead done: `BEADS_ACTOR="{{HUMAN}}" bd set-state <id> loop=done`.
3. Fast-forward `main` in the primary checkout: `git pull --ff-only`.
<!-- END LOOP INTERACTIVE -->
