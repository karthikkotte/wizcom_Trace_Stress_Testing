# Run Ollama to fill Excel column O

Ollama does **not** fine-tune weights from the markdown. `Modelfile` bakes [TOE_Change.md](TOE_Change.md) (no flowchart) into model `toe-change-logic`. The script then scores each `DT-*` row from columns **J** and **K** and writes the verdict into column **O** (`Explaination` / LLM Verification).

Workbook: `app_Input/testcases/Trace_TOE_Change.xlsx` sheet `TOE`. Close it in Excel first.

## Once: create the custom model

Ollama must be running (`ollama list` works).

```text
cd D:\Wizcom\pythonPrograms\trace_StressTesting
ollama create toe-change-logic -f Original_Testcases\Logic_and_md_files\TOE_Change\Modelfile
```

If create is skipped, the script falls back to `llama3.1:8b` and sends the markdown as the chat SYSTEM prompt on every call.

## Each time: fill column O

```text
cd D:\Wizcom\pythonPrograms\trace_StressTesting
python helper_Scripts\toe_ollama_column_o.py
```

Optional:

```text
python helper_Scripts\toe_ollama_column_o.py --model qwen2.5-coder:14b
python helper_Scripts\toe_ollama_column_o.py --limit 3
```

Env: `TRACE_TOE_OLLAMA_MODEL`, `TRACE_TOE_CHANGE_XLSX`.

Per-case logs: `logs/llm_analysis/llm_toe_<DT-id>.log`.
