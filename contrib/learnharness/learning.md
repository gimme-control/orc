# Learning at the point of highest leverage

*Research and design note · 29 December 2026 · The reasoning behind the learn skill*

**The goal is to acquire depth on demand.** When a problem deserves your attention, you should be able to enter an unfamiliar field, understand the details that matter, and make a consequential decision while agents keep the rest of the project moving.

There are two abilities here.

1. **Navigation.** Where would an hour of my involvement change the outcome most?
2. **Depth acquisition.** Once I choose that problem, how quickly can I develop enough independent judgment to help solve it?

For now, the founder owns navigation. The opportunity for a learning harness is the second question.

## Why delegation can feel like a slot machine

Hiring a hundred talented people gives you capacity. You still have to decide what to pursue, communicate what good looks like, and recognize when a plausible result is wrong. Agents make it cheap to accumulate capacity much faster than you develop those abilities.

The failure can look like progress. You give high-level direction, skim a convincing explanation, approve the diff and move on. Weeks later, a failure forces you into technical details you have never had to understand. The agent has accumulated experience with the system. You have accumulated decisions you can no longer explain.

Learning improves both delegation and verification. You can specify better constraints, notice missing evidence and ask sharper questions. Independent tests, external evidence and specialist review remain necessary. An agent can confidently explain a mistaken assumption, especially when it agrees with yours.

Orc already makes it easier to get from a claim to a conversation, diff or test. The open question is how to make that access produce **judgment you can use on the next problem**, even when you're busy and inclined to accept the answer.

## What is worth knowing?

Suppose competitors have comparable models and compute. Where success is easy to verify, running more attempts may buy a large advantage. Consider the harder case where the goal is uncertain, feedback is slow, and several plausible answers disagree.

People can still differ in what they pursue, what they believe about the world, their standards for quality, the evidence they obtain firsthand and where they commit scarce resources. A founder can start with an intuition. The advantage grows as they discover things that change their decisions before competitors do.

Three kinds of knowledge matter.

| Kind | Question | How to acquire it |
| --- | --- | --- |
| Fundamentals | What causes what, and under which assumptions? | Study the few principles needed to reason about the problem. |
| Frontier knowledge | Where do current approaches fail? What recently became possible? | Examine strong implementations, research, failures and expert disagreements. |
| Firsthand knowledge | What have we discovered that a competitor with the same model might miss? | Build, observe users, run experiments and investigate surprises. |

The right balance moves over time. Product taste might dominate one week, inference costs the next. The familiar contrast between a design-led founder and a hands-on programmer is useful only up to a point. The same founder may need both kinds of depth in a single project.

**A useful filter is to name the decision that learning could change.** Give extra weight to knowledge that affects many future decisions, exposes expensive mistakes or unlocks several other topics. Allow room for fundamentals whose payoff extends beyond today's task. A gap that keeps resurfacing deserves dedicated study.

## Emergence illustrates the difference

The creative bet behind Emergence is that living inside a world of autonomous AI people will make a compelling game. You can start building from that intuition before interviewing players. The important move is to separate three claims.

1. Artificial societies develop surprising behavior.
2. People enjoy watching those societies.
3. Players care enough about living in them to return.

The project's experiment log describes a garden maintained after its founder died and a rule protecting cows for breeding even though cows could not breed. These observations support the first claim. They leave the other two open.

Suppose the decision is whether to invest next in more sophisticated societies or in making existing events matter to the player. Start with the garden. Did the player know its founder? Could they see who kept it alive? Could they intervene? Did they later return to see what happened?

A small playtest could compare two ways of presenting the same history. Watch what players notice, what they choose to do and what they remember later. If players never discover the garden's history, richer simulation alone may leave the experience unchanged. If they discover it and still don't care, investigate their ability to influence the outcome.

That is a reason to study game design, attention and emotional investment now. If the next constraint is the cost of running a hundred minds, the learning agenda shifts to inference and systems engineering.

*Project sources available locally include `emergence/DESIGN.md`, `MA-Craftax/minds/README.md` and `MA-Craftax/EXPERIMENTS.md`. The playtest is a proposal.*

## What the research suggests

**Learn inside real work.** [John Shook's account of Toyota](https://www.lean.org/the-lean-post/articles/reflecting-to-learn-takeaways-and-reflections-on-the-a3-process/) describes new graduates receiving a real problem, a mentor and a method for investigating it. In [Ashlee Vance's account of early SpaceX](https://gidemy.com/Downloads/Books/Business/Motivation%20and%20Inspiration/elon%20musk%20tesla%20spacex%20and%20the%20quest%20for%20a%20fantastic%20future.pdf#page=138), engineers describe Musk combining textbook study with detailed questioning about actual components. These are examples of how work can organize study. They don't establish which method is fastest.

**Learn what experts notice.** [Gary Klein's ShadowBox](https://www.gary-klein.com/sb) asks learners to rank possible actions and explain their reasoning before comparing it with an expert panel's. [A review of 12 surgical training studies](https://pubmed.ncbi.nlm.nih.gov/34904648/) found benefits from making experts' usually implicit judgments explicit. The transferable idea is to surface the observation that changed the decision. An AI recommendation alone carries less authority than an expert panel or an observed outcome.

**Make the learner produce some reasoning.** [Chi and colleagues](https://www.sciencedirect.com/science/article/pii/0364021394900167) found benefits from prompting students to explain material to themselves. [Anthropic's randomized programming study](https://www.anthropic.com/research/AI-assistance-coding-skills) found lower immediate mastery with AI assistance, with the largest gap in debugging. Stronger learners used AI in several ways, including conceptual questioning. Those usage patterns were observational.

**Spend friction carefully.** In a [199-person decision study](https://arxiv.org/abs/2102.09692), interventions that made participants think before relying on AI reduced overreliance. Participants gave the most effective designs the lowest subjective ratings. This helps explain why an optional deep dive may go unused and mandatory probing may drive people away.

These studies address different tasks and populations. None establishes the optimal workflow for a founder managing agents across domains.

## What existing tools offer

| Tool | Mechanism worth trying |
| --- | --- |
| [LearnHarness](https://github.com/amosblomqvist/learnharness) | Persistent knowledge graph, prerequisite diagnosis, guided teaching and practice. Its [Teach workflow](https://github.com/amosblomqvist/learnharness/blob/main/docs/getting-started.md) starts with probing, which can be costly during frequent context switches. |
| [LearningHarness](https://github.com/learningharness/learningharness) | A separate project that observes selected coding context and prepares optional explanations and practice while work continues. |
| [Math Academy](https://www.mathacademy.com/how-our-ai-works) | Uses prerequisite relationships and demonstrated knowledge to select what to learn next. |
| [Claude Code output styles](https://code.claude.com/docs/en/output-styles) | Explains choices during implementation or leaves pieces for the learner to write. |
| [DeepWiki](https://docs.devin.ai/work-with-devin/deepwiki) | Generates architecture diagrams and documentation linked to source code. |
| [VibeCheck](https://github.com/githipo/vibecheck) | Suggests risky areas of a codebase and checks comprehension. |
| [OpenMAIC](https://github.com/THU-MAIC/OpenMAIC) | Organizes interactive lessons around project milestones. |
| [Claude Flashcards](https://github.com/aybidi/claude-flashcards) | Turns coding sessions into material for spaced review. |

These are documented capabilities. We found no comparative evidence establishing a best tool for this workflow.

## A proposed learning loop

Start with **the problem, the evidence and your existing knowledge graph**. Work backwards from the decision to the smallest set of concepts you need to exercise judgment.

1. **Choose one live decision.** Write down what you need to decide and what evidence could change your mind. Let other work continue.
2. **Start with the artifact.** Open the failing test, trace, design, experiment or user session. Explain enough to orient a newcomer immediately. Ask a diagnostic question only when the answer changes what to teach next.
3. **Expose the key judgment.** Before revealing the proposed solution, make a prediction, rank explanations or choose the next measurement. If you have no foothold, study one worked example first.
4. **Compare against reality.** Inspect the implementation, run a discriminating test or observe a user. Ask which cue you missed and where the agent's explanation could be wrong. Keep unresolved claims open.
5. **Apply what you learned.** Change the spec, design a test, reject an approach or make the decision. Escalate recurring gaps into focused study.
6. **Check transfer later.** On a related problem, see whether you recognize the issue independently. Record what you demonstrated and where you still needed help.

The knowledge graph should distinguish exposure, explanation and independent application. Link concepts to prerequisites and evidence from actual work. A fluent conversation is weak evidence of mastery. A correct diagnosis in a different setting is stronger. Reuse that evidence to reduce repeated probing.

## A worked example from Orc

In commit `e9ae1ca`, opening a chat failed on an older database because `tasks.worktree` was missing. Fresh databases worked. The [migration check](../../src/store.cpp) could classify the old database as current and skip the upgrade.

A useful moment for learning comes before seeing the patch. Given those symptoms, **which database would you build for a regression test, and why would a clean installation hide the failure?**

The [regression test](../../tests/test_orc.py#L175) removes columns to simulate older schemas, reopens the database and exercises existing work and a new chat. The general lesson is that reaching a valid state through an upgrade is a separate claim from creating that state from scratch.

The next time an agent changes a persistent format, can you identify the old state that needs testing before the agent suggests it? That is evidence the lesson transferred.

## First experiment

Use [the learn skill](README.md) for a week, inside the project. It keeps the loop above and
drops what made LearnHarness slow for this: the opening quiz, the plan to approve and the
separate practice sessions. One guess per step takes their place.

Pick one consequential decision per working day. Study it while agents work or reconstruct it
afterwards from the original evidence.

At the end of the week, review three questions.

- **Judgment.** Which decisions, tests or priorities changed because of what you learned?
- **Transfer.** Where did you independently recognize a similar problem later?
- **Cost.** How much time went into useful study, repeated diagnosis and interruptions?

A week can reveal friction and early signs of learning. Longer-term retention needs a later check. Build more, such as a graph view, only for a gap that keeps coming back.

**The measure of success is what you can now decide, build or challenge independently.**
