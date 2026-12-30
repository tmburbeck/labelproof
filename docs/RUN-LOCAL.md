# Run it on your own computer

Everything here is free and stays on the computer. The Windows steps have not been tested yet: they were written on Linux, where the same
commands work. Allow about 5 GB of disk.

## Set up once (Windows, in PowerShell)

```powershell
winget install astral-sh.uv
winget install Git.Git
winget install llama.cpp
winget install PostgreSQL.PostgreSQL.17
```

Open a new PowerShell window. The PostgreSQL installer may ask you to choose a password; it replaces `PASSWORD` below.

```powershell
git clone https://github.com/tmburbeck/labelproof
cd labelproof
uv sync
uv run python -c "import gzip,pathlib as p; p.Path('data/dev').mkdir(parents=True,exist_ok=True); p.Path('data/dev/pdf-cases.jsonl').write_bytes(gzip.open('benchmark/dev.jsonl.gz').read())"
$env:LABELPROOF_DSN = "postgresql://postgres:PASSWORD@localhost/labelproof"
uv run python -c "import os,psycopg,pathlib as p; d=os.environ['LABELPROOF_DSN']; psycopg.connect(d.rsplit('/',1)[0]+'/postgres',autocommit=True).execute('CREATE DATABASE labelproof ENCODING UTF8 TEMPLATE template0'); psycopg.connect(d,autocommit=True).execute(p.Path('db/schema.sql').read_text())"
uv run python -m labelproof.load --dsn $env:LABELPROOF_DSN --split dev --cases data/dev/pdf-cases.jsonl
```

## Run

Start the model in one window and leave it open. The first start downloads 2.7 GB.

```powershell
llama-server -hf unsloth/Qwen3.5-4B-GGUF:Q4_K_M -c 32768 -np 1 --reasoning off --cache-ram 0 --port 8080
```

**Keep `--cache-ram 0`.** Without it, llama.cpp saves up to 8 GB of old prompts on top of the model, which is too much for a 16 GB computer: in
testing it reached 13.9 GB and was shut down by the system. If the server does stop, the run stops too. Start both again to continue.

In a second window, set `LABELPROOF_DSN` again, then:

```powershell
uv run labelproof run dev-4b --split dev --limit 5
```

Allow about 2 minutes for a typical label; a very long one took 52. Your computer may differ. Avoid heavy work on the computer meanwhile: it can halve the speed.

**To stop, press Ctrl+C. To continue, run the same command.** Finished labels are never repeated. After a crash or power cut, the label that was
being read waits until its lease ends, 35 minutes by default.

## Look at the results

```powershell
uv run labelproof status dev-4b
uv run labelproof letters list --run dev-4b
uv run labelproof letters show 1          # each failed claim beside the source text
uv run labelproof released dev-4b --out runs/dev-4b-released.jsonl   # the records to use
uv run labelproof export dev-4b --out runs/dev-4b.jsonl              # everything, for scoring
uv run python evals/score.py --cases data/dev/pdf-cases.jsonl --run dev-4b=runs/dev-4b.jsonl
```

**Check for missing doses.** When only the doses fail, a record is released without them: it says `"doses": null` and `DOSES MISSING`, and `released`
prints how many there are. Never use such a record as if it were complete. Its `doses_withheld` letter asks you to add the doses.

A letter is settled with `requeue`, `discard`, or `correct --file fixed.json`, each with `--by` and `--note`. `letters payload 1` prints the
record to edit. A correction has to pass the same rules as the model.

## Weekly review

Look at a random sample of released records. No rule can see every mistake.

```powershell
uv run python evals/review.py sheet --cases data/dev/pdf-cases.jsonl --run runs/dev-4b.jsonl --size 20 --seed 2027-W01 --plant 3 --out runs/review
uv run python evals/review.py check --out runs/review --found 3,17
```

`sheet.md` shows each value beside the label. Write down the numbers of the wrong records first, then run `check`: it tells you which of the three
planted errors you found, and any other number you gave may be a real mistake.

## Cost

A run with no budget refuses to start if a paid API key is set, and only accepts a model server on the same computer. `--claude MODEL` uses a
Claude subscription instead, which counts against your plan's limits, or a [paid API key](architecture/SYSTEM.md#using-a-paid-api-key-optional) if one is set. If you have turned on paid extra usage for your plan, turn it off first:
this program cannot see that setting.
