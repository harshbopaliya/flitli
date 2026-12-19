# Benchmarks

`flitli eval` measures whether Flitli really gets everyday tasks done, in the languages people speak. Every task runs in a fresh, throwaway folder in each of 10 languages (English, Hindi, Bengali, Tamil, Telugu, Marathi, Gujarati, Kannada, Malayalam and Punjabi), and it passes only when the folder afterwards shows it was done, or the answer is right. Saying "done" is not enough.

The 10 tasks (100 runs per model) are in `src/flitli/data/eval_tasks.json`: make a folder, write a note, rename a file, move the PDFs into a folder, count the photos, copy a file, list the text files, zip a folder, name the biggest file and make a CSV file.

## Results

No model results yet. To add them (this calls the models, so it costs a little):

```
flitli eval --provider anthropic:claude-haiku-5-5 --provider gemini:gemini-3.5-flash --provider openai:gpt-6.1-mini --markdown BENCHMARKS.md
```

`--language hi` or `--task move-pdfs` runs a part of the suite, `-o results.json` keeps every run's details, and `flitli eval --dry-run` replays scripted steps with no model to check the suite itself.

The agent can only answer yes to its own questions (to replace or delete a file, or run a risky command) when everything it names is inside the throwaway folder and it installs or downloads nothing.
