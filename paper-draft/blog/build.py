"""Write index.html from the page head and body and the generated figures."""

from pathlib import Path

import fig1
import later
import more
import results
import story

HERE = Path(__file__).parent
FIGURES = {"{{FIG1}}": fig1.figure, "{{FIG2}}": results.pareto, "{{SCORES}}": results.scores, "{{FIG3}}": results.rates,
           "{{FIG4}}": more.timing, "{{FIG5}}": more.chain, "{{FIG6}}": more.consult, "{{FIG7}}": story.interventions, "{{PROMPTS_TABLE}}": story.prompt_table,
           "{{FIG8}}": story.generalization, "{{ROBUST}}": later.robustness,
           }

page = (HERE / "head.html").read_text() + (HERE / "body.html").read_text()
for slot, draw in FIGURES.items():
    page = page.replace(slot, draw())
(HERE / "index.html").write_text(page)
