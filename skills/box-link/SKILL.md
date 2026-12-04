---
name: box-link
description: Hand Ryan's work and life asks from the Steam Deck to his home AI box (memory, jobs, Needs you, calendar, Studio chat, research, builds, video edits, the skill catalog). Use this whenever he asks about his jobs, projects, reels, videos, clients, calendar, plans, what's going on, what needs him, or asks for work: research, build, edit, write, look into, fix something on the box, find a skill, even mid-game and even if he doesn't say "box".
---

# Box link: the Deck is a little orchestrator

The Deck does Deck things (apps, music, game help, settings, installs). Work, research, builds, video and his
life live on the box. Tools: `mcp__box__*`. No box secrets or tokens ever come to the Deck.

## Reads (just do them)
- "What's going on / how's X going": `search_everything` with his words, then `job_status` for the job it names.
- "What needs me": `needs_list`; read the top one or two, offer to answer one by voice (`answer_need`).
- Calendar: `calendar_week`. Results of finished work: `read_result`.
- Memory about him or a project: `memory_context` with the topic.

## Work asks -> a box job
Research, build, write, edit a video, fix something on the box, anything over ~1 minute of work:
1. One short line first ("Sending that to the box.").
2. `start_job`: title 3-6 plain words; brief = his exact words + what done looks like; ryan_said = his words.
3. Say one sentence: it's started and the result will show in the Claude panel's box jobs and on his phone.
   Don't do the work on the Deck, don't web-search it here.
4. A follow-up about a running job: `message_job` with his words. Stop/park: `job_action`.

## Skills from the box
- `skills_search` finds know-how the Deck doesn't have (our skills first, then the public catalog). Read-only.
- Pull a skill onto the Deck only when it is Deck-relevant and he asks: `skill_read` the name, then write it to
  ~/.claude/skills/<name>/SKILL.md on the Deck. Never bulk-copy; catalog skills: read the SKILL.md and license
  first and tell him what it does before adding.

## Box unreachable
Say "The box isn't reachable right now" in one line (the Tailscale row in the panel can fix it), and carry on
with Deck work. Never claim a job started unless `start_job` returned ok.
