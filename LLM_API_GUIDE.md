# LLM API guide and next steps

PocketPay runs today with **no AI at all**. It uses the "Offline keyword analyzer", which is a word list, not an AI.
To show judges a real AI reading the messages, set up at least one provider below.

## How PocketPay talks to an AI (in one minute)

* The file `src/llm_client.py` sends the message to an AI and asks for a JSON answer:
  risk level, confidence, words it didn't understand, and a short explanation for the student.
* It tries the providers **in order**. If one fails (no internet, rate limit, error), it moves to the next one.
  A provider that just failed is skipped for 60 seconds.
* Every call has a time limit (30 s online, 60 s for Ollama) and only 1 retry, so nothing hangs.
* The sidebar's **AI providers** list shows a green dot for each provider that is ready.
  Each result shows which provider answered.
* Whatever the AI says, **the final decision is still made by the Python rules** in `src/guards.py`.

## Option A: Ollama (free, runs on your laptop, works without Wi-Fi). Do this first.

1. Download and install Ollama from **ollama.com**.
2. Open a new terminal and download a model that fits your laptop's memory (RAM):
   * under 8 GB: `ollama pull qwen3:1.7b`
   * 8 GB: `ollama pull qwen3.5:4b`
   * 16 GB (like this laptop): `ollama pull qwen3.5:9b` (the default PocketPay expects: the most accurate model that fits)
3. Test it: `ollama run qwen3.5:9b "Say hello"`
4. If you pulled a different model, open `config.py` and change `"model": "qwen3.5:9b"` (and the name) in the Ollama line.
5. Restart PocketPay (`python app.py`). "Ollama qwen3.5:9b" should get a green dot.

No key is needed. Ollama is slower (a few seconds per message on a normal laptop) but has no limits.

## Option B: Groq (free, very fast, needs internet)

1. Go to **console.groq.com/keys** and sign in.
2. Click **Create API Key**, give it a name, and **copy it straight away** (it is shown only once).
3. In the `pocketpay` folder, make your private settings file: `copy .env.example .env`
4. Open `.env` and paste the key after the equals sign: `GROQ_API_KEY=gsk_your_key_here`
5. Restart PocketPay. Both "Groq GPT-OSS 120B" and "Groq GPT-OSS 20B" turn green, because one key works for both models and each model has its own limit.

## Option C: Google Gemini Flash (free, needs internet)

1. Go to **aistudio.google.com/apikey** and click **Create API key**.
2. In `.env`, add: `GEMINI_API_KEY=your_key_here`
3. Restart PocketPay.

## Choosing the order

In `.env`, `LLM_ORDER` sets which provider is tried first:

```
LLM_ORDER=groq70,groq8,gemini,ollama     # the default: Groq first, Ollama last as the offline backup
LLM_ORDER=ollama,groq70,groq8,gemini     # optional while building: local first, saves your free quota
```

If you want a plain HOLD instead of the keyword analyzer when every AI fails, set `USE_OFFLINE_ANALYZER=false`.

## Keep your keys safe

* Keys go **only** in `.env`. That file is listed in `.gitignore`, so it is never uploaded to GitHub.
* Never put a key in code, a screenshot, a slide or a group chat.
* If a key leaks, delete it on the provider's website and make a new one.
* Free tiers may store what you send. PocketPay only uses made-up data, so that's fine.

* **Age check:** Google's Gemini API terms say you must be 18 or older. If you're under 18, ask a teacher or
  parent to create the key, or check with the organisers (they say backup keys are pre-arranged). Read Groq's
  terms too. Ollama needs no account at all.
* **One account per provider.** Making extra accounts to get more free quota breaks the providers' terms
  (the TechX manual says this too). Switch models or providers instead, which PocketPay already does.

## Which provider should I use?

| | Best for | Speed | Downside |
|---|---|---|---|
| **Groq GPT-OSS 120B** (recommended main AI) | Best mix of quality and speed, follows JSON well | Very fast (about 1 s) | Free daily limit; needs internet |
| **Gemini Flash** | Good second opinion from a different company | Fast | Free limit; 18+ terms |
| **Ollama qwen3.5:9b** (recommended backup) | Works with no Wi-Fi and no limits | Slow on a laptop without a graphics card (roughly 10-40 s) | Smaller than the online models |

This is now the default order: `groq70,groq8,gemini,ollama`. Groq answers, and Ollama saves you if the Wi-Fi dies.

## The three AI modes (switch them in the sidebar under "AI mode")

| Mode | What happens | Cost |
|---|---|---|
| **Single** | One AI answers: Groq first; if it fails, Groq 8B, then Gemini, then Ollama | 1 call |
| **Smart** | Same as Single, then **code checks the answer**. If the AI was confident (0.80 or more), rated the risk low and understood every word, that's it. Otherwise the council is called for a second opinion | 1 call for easy cases, 3-4 for hard ones |
| **Council** (default) | Every AI votes on every message. The council sits even with no message (or a blocked attack): then it only sees the facts and its vote is advisory, shown but not used by the rules | 3-4 calls every time |

Payments with no message (like a canteen snack) never call any AI, in every mode.

In Smart mode, the first answer is reused as one of the council's votes, so Groq is never asked twice.
The step-by-step log shows either "Smart mode: one answer is enough" or "Smart mode: calling the council" with the
reason. The 0.80 trigger is a slider on the Rules page ("Smart mode: when to call the council").

## Council: Groq and Gemini vote, Groq writes the overview

> **Current setup (20 Nov 2026):** the council is **Groq (2 votes) + Gemini (2 votes)**, and Groq GPT-OSS 20B writes the
> summary. Ollama is the **offline backup only**: on this laptop (no graphics card) one Ollama vote took about 110 s,
> far over the 30 s council limit. The rules below still describe how a 3-member council works if you add Ollama back
> (`COUNCIL_MEMBERS=groq70,gemini,ollama` and `COUNCIL_JUDGE=ollama` in `.env`), e.g. on a laptop with a graphics card.

This is what runs in **Council** mode, and in **Smart** mode for the hard cases. Set it with `AI_MODE=council` or `AI_MODE=smart` in `.env`.

1. **AI:** Groq, Gemini and Ollama each read the message **at the same time** and vote (risk, confidence, unclear words).
   **Groq's and Gemini's votes count 2 each, Ollama's counts 1** (`COUNCIL_WEIGHTS` in `config.py`).
2. **CODE** merges the weighted votes (`merge_votes()` in `src/guards.py`):
   * risk = weighted average (low 0, medium 1, high 2), and confidence = weighted average;
   * at least **80% of the vote weight must agree**. If Groq or Gemini disagrees, that's 40% dissent,
     so confidence drops to 0.5 and **the payment is held**. If only Ollama disagrees (20%), it's noted
     in the log but can't change the result on its own;
   * an unclear word only counts if voters worth 2 or more mention it.
3. **AI:** Ollama (the "judge") reads the votes and writes **one friendly overview** for the student.
   It does not decide anything: the guard rules still do.
4. **30-second deadline** (`COUNCIL_DEADLINE_SECONDS`): a vote that arrives later is ignored. If Ollama's
   overview isn't ready in time, the decision goes ahead without it, using the strongest model's explanation.
   When the overview does arrive, it's added to the step-by-step log and the AI box, marked "arrived late". It
   never changes the decision.
5. **Early finish:** if Groq and Gemini **agree on the risk** and **both are at least 75% confident**, the council
   doesn't wait for Ollama's vote or its overview (`decisive_without()` in `src/guards.py`). The 75% isn't a guess:
   Ollama is 1 of 5 votes, so even a 0%-confident Ollama vote would keep the result at
   0.75 × 4/5 = 0.6, the guard's minimum. In other words, the code only stops waiting when Ollama
   mathematically can't change the decision. The overview still gets added to the log later.
6. If Groq and Gemini both fail, Ollama's vote is the only one left, and the guard rules decide as normal.

Each vote and the merge show up in the step-by-step log, and the result shows a small table of the votes.
If a member isn't set up, it is skipped. If nobody answers, PocketPay falls back to the normal chain.

Things to know:
* It uses about **4 times more quota** per message (3 votes + 1 summary).
* It's only as fast as the **slowest** member, and Ollama on a laptop is slow. For a snappy demo you can make a
  fast model the judge: `COUNCIL_JUDGE=groq8` in `.env`. You can also pick members: `COUNCIL_MEMBERS=groq70,gemini,ollama`.
* Why it's good for judges: models disagreeing is a sign of real uncertainty, and the code treats it that way
  instead of trusting whichever AI sounded most confident.

## Next steps (in order)

1. **Set up Ollama** (option A) and check its dot turns green.
2. **Run all tests with the real AI:** open "Test all scenarios" and click Run. A real AI can answer differently
   from the offline analyzer. Look closely at S02, S06 and S16. If one fails, read its step-by-step log
   to see what the AI said, then adjust the prompt in `src/llm_client.py` or a rule in the Rules page.
3. **Add Groq** (option B) as the fast online option and run the tests again.
4. **Check the brief's interface rule.** The competition brief lists "Streamlit, Gradio, or terminal" as the
   interfaces. This dashboard is a custom web page (Flask + HTML/CSS). Ask your teacher or the organisers
   whether that's allowed. If it isn't, the terminal demo (`python cli.py --demo --verbose`) already meets the rule,
   and the same backend can be put behind a Streamlit page.
5. **Practise the 3-minute demo script** in `README.md`, section 7.
6. **Prepare for "what if" questions** (no code needed): run **S12** (450 AED at the bookstore, put on Hold).
   In its result, scroll to **What if the rules were different?**, drag "Max auto-pay to a campus shop" from 100 to 500,
   and click **Re-run with these rules**. The card shows *Before: On hold → After: Cleared*. Click **Reset rules** afterwards.
   Try S05 too: the panel explains that hard evidence (an attack on the AI) can't be changed by any number.
7. **Put it in Git** and commit after each working change, as the TechX manual asks.
