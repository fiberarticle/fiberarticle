<div align="center">

<img src=".github/assets/readme/wordmark.png" width="294" alt="Fiberarticle">

<img src=".github/assets/readme/tagline-ai-agents.png" width="820" alt="AI Agents who researches, performs literature reviews, and writes publication-ready manuscripts.">

[Try Fiberarticle](https://app.fiberarticle.com) &nbsp;|&nbsp; [Website](https://fiberarticle.com) &nbsp;|&nbsp; [Pricing](https://fiberarticle.com/pricing/) &nbsp;|&nbsp; [Blogs](https://fiberarticle.com/blogs/)

[![Follow Fiberarticle on X](https://img.shields.io/badge/%40fiberarticle-000000?style=flat-square&logo=x&logoColor=white)](https://x.com/fiberarticle) [![Available on Microsoft Marketplace](https://img.shields.io/badge/Microsoft%20Marketplace-available-0078D4?style=flat-square&logo=microsoft&logoColor=white)](https://marketplace.microsoft.com/en-us/product/saas/fiberarticle.fiberarticle?tab=Overview) ![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-4f90e4?style=flat-square)

</div>

<br>

<a href="https://fiberarticle.com/hero/demo.mp4">
  <img src=".github/assets/readme/demo-poster.png" alt="Watch the Fiberarticle product demo" width="100%">
</a>

<p align="center"><sub>Click the picture to watch the product demo.</sub></p>

<br>

## Why Fiberarticle

A good research paper starts long before the first sentence. You search many databases, open hundreds of PDFs, note down what each paper did, find where the gaps are, and only then start writing. For most students and researchers this takes weeks, and a lot of that time goes into searching, copying and keeping track.

Fiberarticle does this groundwork for you. Just describe your topic in your own words, the way you would explain it to a friend. It searches more than 200 million scholarly papers, picks the ones that truly match, reads the open-access ones in full, and gives you a research report, a literature review or a full article. Every point it makes is tied to a real paper that you can open and check.

You stay in charge. You read the output, edit it with AI help, pick your journal's template and export the final file.

## Who it is for

- **Students** doing their B.Tech, M.Tech, Masters or PhD who need a literature review or a strong first draft for a project or thesis.
- **Researchers and faculty** who want to understand a new area quickly, or keep up with what is new in their own field.
- **R&D and innovation teams** who need clear, cited answers before taking a decision.
- **Universities and institutions** that want one research tool for many people, bought through Microsoft Marketplace.

## Meet the agents

Fiberarticle has four AI agents. Pick one, type what you need and press send.

<img src=".github/assets/readme/dashboard.png" alt="The Fiberarticle dashboard with the four agents to pick from and a box to type your topic" width="100%">

<p align="center"><sub>The dashboard. Pick an agent, type your topic and press send.</sub></p>

| Agent | You give it | You get back |
| --- | --- | --- |
| **Agent** | Any research task, in your own words | The finished work: cited answers, tables, figures, code or a whole article, with every step shown |
| **Researcher** | A topic, a question or a hypothesis | A research report with numbered citations and the full list of sources |
| **Literature Reviewer** | A topic for a review | An evidence matrix of every paper, plus trends, methods, datasets, gaps and future work |
| **Article Writer** | What your article should be about | A complete article, section by section, ready to edit and export |

### Agent

Ask for anything in your own words. It searches papers, reads your files, runs code in a closed box, checks its own figures, and shows every step while it works. It answers with citations you can open. Use our AI, your own API key, or a model on your own computer.

<img src=".github/assets/readme/agent.png" alt="The Agent answering a question with a chart it made and citations to the studies" width="100%">

<p align="center"><sub>One question, 41 sources, a chart and a table. Every step can be opened.</sub></p>

### Researcher

Give it a topic and it runs a deep search across arXiv, OpenAlex, Semantic Scholar and Crossref. You can watch every step live as it plans, searches, screens, reads and writes. It keeps up to 40 of the most relevant papers, and a run usually takes between 15 and 40 minutes depending on the topic. When the report is ready, one click on **Generate article** turns it into a full manuscript.

<img src=".github/assets/readme/researcher.png" alt="A finished Researcher run with the agent's steps on the left and the cited report on the right" width="100%">

<p align="center"><sub>A finished run. The agent's twelve steps are on the left, and the cited report is on the right.</sub></p>

### Literature Reviewer

Made for the review chapter of a thesis, or for a full review paper. Every selected paper gets its own row: what it proposes, how it was done, and its limitations and research gaps. Then the agent reads the whole table together to find trends, common methods, datasets, open gaps and future work. You can search the matrix, sort it by year or by citations, and download it as CSV.

<img src=".github/assets/readme/literature-review.png" alt="The evidence matrix of a literature review, with paper details, implementation and research gaps for each paper" width="100%">

<p align="center"><sub>The evidence matrix. One row per paper, with its source and whether the full text was read.</sub></p>

### Article Writer

It researches first and then writes. Your article comes with an Abstract, Introduction, Related Work, Methodology, Results, Discussion, Conclusion and References. Open it in the editor and change anything yourself, or select any part and ask the AI to improve the writing, simplify it, make it sound more human, rewrite it for clarity, expand it, shorten it, change the tone or translate it.

<img src=".github/assets/readme/article-editor.png" alt="The article editor with a journal template, a citation style and the list of sections" width="100%">

<p align="center"><sub>The article editor, here with the IEEE template and IEEE citations.</sub></p>

## How it works

The webapp and the API run on one Oracle Cloud server. The four agents search real scholarly sources, use the AI model you choose, and save your work in Postgres.

<img src=".github/assets/readme/how-it-works.png" alt="Fiberarticle architecture: your browser reaches the Next.js webapp and the FastAPI server through Caddy on an Oracle Cloud VM. FastAPI runs the four AI agents, which search arXiv, OpenAlex, Semantic Scholar, Crossref and Unpaywall, call the chosen AI model and save to Supabase Postgres" width="100%">

### Why you can trust the output

- **Real papers only.** Every source comes from arXiv, OpenAlex, Semantic Scholar or Crossref, with its DOI wherever one exists.
- **Full text, not just abstracts.** Open-access PDFs are found through Unpaywall and read in full. Each paper clearly shows whether its full text was read.
- **Every claim is cited.** Numbered citations like [3] point to the exact paper in the reference list.
- **It checks its own work.** If the evidence is thin, the agent writes new search queries and goes again, up to two more rounds, before it writes anything.
- **Journal quality at a glance.** Papers carry their Scimago quartile, from Q1 to Q4, so you know where each one was published.
- **Nothing is lost.** If a run stops midway, it can continue from the same step instead of starting again.
- **Tested, not assumed.** The [evaluations](evaluations) folder has the scripts we use to measure screening against human decisions and to check that citations really support the sentences they sit in.

## From draft to submission

Fiberarticle does not stop at a draft. It gets your article into the shape your journal expects.

- **6 journal templates:** Generic manuscript, IEEE, ACM, Elsevier, Springer Nature and NeurIPS.
- **58 citation styles:** APA, IEEE, Vancouver, Harvard, Chicago, MLA, Nature, The Lancet, ACM, Springer, Elsevier and many more.
- **Export the way you need:** Word (.docx and .doc), PDF, HTML, or a LaTeX project that opens and compiles on Overleaf as it is.
- **Bring your own papers:** attach your own PDFs to a task, and they are always included as sources along with the papers the agent finds.

## Use the AI model you like

Choose how Fiberarticle thinks in **Settings, AI Model**:

- **Fiberarticle AI:** zero setup, managed by us. Nothing to configure.
- **Bring your own key:** use your own OpenAI, Anthropic, Google Gemini, Azure OpenAI, DeepSeek, Groq or OpenRouter key. Keys are stored encrypted and are never shown again or logged.
- **Local LLM:** connect your own Ollama, vLLM or LM Studio endpoint and run the model on your own hardware.

<img src=".github/assets/readme/settings.png" alt="The AI Model settings with Fiberarticle AI, Bring your own key and Local LLM options" width="100%">

You can sign in with email and password, with Google, or with a Microsoft work, school or personal account.

## Pricing

Subscribe, or pay once and use it forever. Every plan opens every agent and feature of the app. The Journal Finder on the website comes with the yearly plan only.

- **Monthly:** ₹999 a month, with 30 research tasks a month.
- **Yearly:** ₹4,799 a year, with 30 research tasks a month. That is 60% less than paying by the month.
- **Lifetime:** ₹19,999 once, plus payment gateway charges, with unlimited research tasks and nothing to renew.

Individuals in India pay securely through Razorpay. Plans renew by UPI Autopay or card; lifetime access also takes net banking and wallets.

- **Universities and organisations:** buy a 5-year plan through [Microsoft Marketplace](https://marketplace.microsoft.com/en-us/product/saas/fiberarticle.fiberarticle?tab=Overview) using your existing Microsoft billing.
- **Want us to do it for you?** [Contact us](https://fiberarticle.com/contact/) and tell us what you need.

<img src=".github/assets/readme/pricing.png" alt="The Fiberarticle pricing page: subscribe for 999 rupees a month or 4,799 a year, pay 19,999 once and use it forever, or contact us and we do the work for you" width="100%">

Before paying, you can sign up and look around the dashboard. See the [pricing page](https://fiberarticle.com/pricing/) for full details.

## License

The source code is available under the [PolyForm Noncommercial License 1.0.0](LICENSE). You can read, run and change it for personal, research, educational and other noncommercial use. Commercial use needs a separate licence, so [contact us](https://fiberarticle.com/contact/) for that. The hosted app at [app.fiberarticle.com](https://app.fiberarticle.com) is a paid service. Third-party files in this repository, such as fonts, LaTeX classes and citation styles, keep their own licences.

<br>

<div align="center">

**Research faster. Write with evidence. Submit with confidence.**

[Start with Fiberarticle](https://app.fiberarticle.com)

</div>
