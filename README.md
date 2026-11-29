# WatchDog

**Autonomous runtime supervision for web applications.** WatchDog monitors a live server process, intercepts unhandled exceptions in real time, synthesizes and verifies a safe repair in isolation, and hot-swaps the fix into production in ~2 seconds with zero downtime.

---

## How It Works

1. **Real-Time Crash Interception:** Supervises the live application (`target_app/`) and parses multi-file stack traces (`app.py` and `pricing_engine.py`) the moment an unhandled exception occurs.
2. **AI Patch & Regression Test Synthesis:** Uses the **Google Gemini API** (`google-genai`) with structured JSON output schemas to generate a complete replacement module alongside a standalone `pytest` regression test.
3. **AST Security Firewall & Isolated Sandbox:** Runs static Abstract Syntax Tree (AST) analysis to block unsafe imports or shell execution (`os.system`, `subprocess`, `eval`, `exec`) before running the full `pytest` suite inside a disposable temporary directory.
4. **Atomic Hot-Swap & Immune Memory:** Backs up the previous module, permanently appends the new regression test to `test_app.py`, commits a timestamped Git audit entry, and reloads the live worker.

---

## Project Structure

```text
watchdog-runtime/
├── orchestrator/
│   ├── main.py         # FastAPI control plane, WebSocket telemetry, & chaos scenarios
│   ├── watchdog.py     # Subprocess supervisor & multi-file traceback parser
│   ├── patcher.py      # Gemini API integration & AST module completeness validation
│   ├── sandbox.py      # Static AST security firewall & isolated pytest runner
│   ├── deployer.py     # Atomic file swap, test suite evolution, & Git audit trail
│   └── models.py       # Pydantic telemetry & patch schemas
├── target_app/
│   ├── app.py          # Supervised FastAPI storefront endpoints
│   ├── pricing_engine.py # Core checkout & discount pricing logic
│   ├── store.html      # Storefront UI
│   └── test_app.py     # Evolving pytest regression suite
└── dashboard/
    └── index.html      # Live WatchDog telemetry & fault-injection console