import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

function App() {
  const [health, setHealth] = useState("Checking API…");

  useEffect(() => {
    const controller = new AbortController();
    fetch("/health", { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok || (await response.json()).status !== "ok") {
          throw new Error("API unavailable");
        }
        setHealth("API is running");
      })
      .catch(() => {
        if (!controller.signal.aborted) setHealth("API is unavailable");
      });
    return () => controller.abort();
  }, []);

  return (
    <main>
      <p className="label">Project foundation · Phases 0–1</p>
      <h1>RepoProof</h1>
      <p>Repository evidence starts with source you can trace.</p>
      <p role="status">{health}</p>
      <p>
        The ingestion backend reads public GitHub repositories at a pinned commit
        and reports which files it processed. Use the API documentation at
        {" "}<a href="http://localhost:8000/docs">localhost:8000/docs</a> to try it locally.
      </p>
      <p>Job descriptions, search, and evidence reports come in later phases.</p>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
