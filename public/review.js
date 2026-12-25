// Optional on-device inference. Never transfer visitor data or initiate a model download.
globalThis.renderReview = function renderReview(root, analysis) {
  if (!root) return;
  const run = document.createElement("button");
  const output = document.createElement("p");
  output.setAttribute("role", "status");
  run.type = "button";
  run.textContent = "Review with local AI";
  run.disabled = !analysis.eligible.length || !globalThis.LanguageModel;
  output.textContent = run.disabled
    ? "Local AI needs eligible visits and an installed browser model. Rule-based suggestions work offline."
    : "Uses aggregate counts only. No model downloads or changes to your site.";
  root.replaceChildren(run, output);
  run.onclick = async () => {
    run.disabled = true;
    let session;
    try {
      if (await LanguageModel.availability() !== "available") {
        output.textContent = "The browser model is not ready. No download was requested.";
        return;
      }
      const context = {
        funnel: analysis.funnel,
        friction: analysis.friction.slice(0, 12).map(({kind, count, sessionIds}, index) =>
          ({group: index + 1, kind, count, visits: sessionIds.length}))
      };
      session = await LanguageModel.create();
      output.textContent = "Reviewing funnel and friction counts locally…";
      const reply = await session.prompt(
        "Act as a conversion analyst. Use only the aggregate counts below. Groups may overlap. " +
        "Identify the biggest proportional funnel loss with its denominator, then propose one " +
        "specific UX experiment and one guardrail. Treat causes as hypotheses. Never assume " +
        "lift, revenue or significance. Write at most 120 words. " + JSON.stringify(context));
      output.textContent = "AI hypothesis · " + reply;
    } catch {
      output.textContent = "Local AI review failed. You can still review the evidence below.";
    } finally {
      session?.destroy();
      run.disabled = false;
    }
  };
};
