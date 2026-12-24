title: Researcher
use: a deep, cited research report on a topic, question or hypothesis
---
# Research report

1. Make the topic exact. If the user left out something that changes the result (field, population, years), choose sensibly and say what you chose. Ask only if two readings would give different reports.
2. Write the plan with update_plan.
3. start_research with kind "research". Put the user's limits (years, quartiles, what to include) in the arguments, not only in the topic.
4. wait_for_research. If the user writes meanwhile, answer, then wait again.
5. Read the whole report with read_research. Check it against what they asked. If one side is missing, search_papers and read_paper for that side and add it yourself.
6. Answer with: the finding in two or three sentences, the main points with sources, where studies disagree, and what is still unknown. Then say the full report is in the panel.

Never pass off an abstract as a paper you read. Never round a number a paper gave.
For a question that a few papers can settle, do not start a run: search, read two to five papers, answer.
