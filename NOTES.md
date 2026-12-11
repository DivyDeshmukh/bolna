# Making the agent sound natural in two moments

**Branch:** https://github.com/DivyDeshmukh/bolna/tree/feat/natural-delivery
**Clips:** `demo/clips/`
**Detailed log:** [NOTES_WORKLOG.md](NOTES_WORKLOG.md)

The agent is a loan-collection caller for "Sunrise Finance". I picked two moments where it sounded wrong:

- **Moment A: the caller shares a hardship.** The caller says "I lost my job last month and I really can't pay anything this week." The agent answered at its normal pace and volume with a quick "I am sorry to hear about your situation", and in the same breath asked for a payment date. Nobody talks to a person like that after hearing they lost their job.
- **Moment B: the agent reads an amount and a loan ID.** For ₹1,24,500 the voice said "one **rupee** twenty four thousand five hundred", which is wrong. It read the loan ID LN4572219 as one fast string of letters and digits that is hard to follow and impossible to write down.

What I wanted instead:

- **A.** The hardship reply is a little slower and softer, with a short beat after the apology, and its words take the pressure off. The next reply is back to normal.
- **B.** Amounts are read the Indian way ("one lakh twenty four thousand five hundred rupees") and IDs in small groups ("L N, 4 5 7, 2 2, 1 9"), both a little slower.

The clips are in `demo/clips/`. `before.wav` and `after.wav` are the same scripted call, with the same caller audio. It plays moment A, then moment B, then a normal reply that the caller interrupts. `interrupted_soft_reply.wav` is the call behind the interrupted-turn record below.

## How it works

**The LLM decides when to sound soft.** Only the LLM knows that the caller just shared a hardship, so the prompt asks it to start that one reply with a marker, `[soft]`. A separate classifier call would add a full LLM round trip before the first word. The marker adds nothing, because it arrives with the reply itself. The prompt also changes the words: acknowledge first, take the pressure off, and don't bring up the amount or a payment date in that reply unless asked. That part is a prompt change, not engine code.

**The engine removes the marker before anything is saved or spoken.** bolna streams the LLM reply to the voice in pieces of about 40 characters. A small parser (`bolna/helpers/delivery.py`) reads each piece as it arrives, removes the marker, and notes "this reply is soft". It also spots amounts and IDs. History and the transcript get the clean text, with the digits exactly as the LLM wrote them.

**The voice gets the delivery instructions, and only the voice.** Just before a piece is sent to Cartesia, the synthesizer turns those notes into Cartesia's own tags:

- In a soft reply, every piece starts with `<speed ratio="0.9"/><volume ratio="0.9"/>`, and one `<break time="200ms"/>` goes after the first sentence (the apology).
- Amounts and IDs are written out as words. They're slowed with `<speed ratio="0.9"/>`, then set back with `<speed ratio="1.0"/>`.
- Example:
  - The LLM writes: `[soft] I'm really sorry to hear about your job loss. The pending amount…`
  - Cartesia receives: `<speed ratio="0.9"/><volume ratio="0.9"/>your job loss.<break time="200ms"/> The pending amount on`
  - History stores: `I'm really sorry to hear about your job loss. The pending amount…`

The next reply is normal again because the marker applies to one reply only. The parser resets when a new reply starts.

## Decisions and why

### Models

- **LLM: gpt-oss-120b on Groq.** I first tried gpt-4.1-mini on OpenAI, but the account had no credit (`429 insufficient_quota`). Next I tried Llama 3.3 70B on Groq, which was no longer available (`model_not_found`). gpt-oss-120b is the largest chat model on Groq's free tier, and bolna supports Groq through LiteLLM. It is a reasoning model, and its reasoning counts against `max_tokens`, so the limit is 600 instead of 150. The prompt still asks for 2–3 short sentences. "Before" and "after" use the same model, so the comparison is fair.
- **Voice: Cartesia sonic-3.6, with bolna's API version unchanged.** Cartesia had retired the dated model its docs still listed as stable. The "latest" aliases can change underneath you, and Cartesia had turned off speed and volume on one of them. sonic-3.6 accepted every tag through bolna's existing connection (API version `2024-06-10`), so bolna's connection code didn't change.
- **Speech-to-text: Deepgram nova-3, endpointing 500 ms**, as bolna configures it.

### Test setup and bug fixes

- **A small demo server on bolna's web-call path** (`demo/server.py`), instead of the quickstart route. A web call streams 24 kHz PCM, a higher sample rate than the 8 kHz telephone audio, so the recordings are clearer and the differences easier to hear. The problem with the quickstart route: it never switches on the web-call path. Cartesia then sends 8 kHz telephone audio that the output handler treats as 24 kHz, so every audio chunk looks about 3× shorter than it is. bolna works out what the caller heard after an interruption from those chunk durations, so the quickstart route would have made that part wrong. The demo server reuses bolna's quickstart app, adds a `/webcall/v1` route, and writes each call's transcript to a file.
- **Azure settings for a call that doesn't use Azure.** bolna always creates an Azure OpenAI client for voicemail detection, even when voicemail detection is off, and refuses to start without an endpoint. Placeholder values in `.env` get past the check. With voicemail detection off, the client is never called. No bolna code was changed for this.
- **A scripted caller, not a microphone** (`demo/caller.py`). The caller lines are recorded once as WAV files, so "before" and "after" hear exactly the same audio. The caller plays them in real time, sends playback confirmations back the way a browser does, and interrupts at an exact moment. bolna's quickstart client never sends those confirmations, so bolna could never tell what was heard.
- **The caller has a different voice from the agent**, so the two sides are easy to tell apart, and no real person's voice is in the clips.
- **The "before" agent uses the "after" prompt without the delivery rule.** That way, the rule is the only difference between the two prompts.

### Moment A

- **Speed 0.9 and volume 0.9.** Picked by ear from test clips: 0.85 sounded overdone, and 0.95 too close to normal.
- **The tags are repeated on every piece of a soft reply.** When I put them on the first piece only, the later pieces drifted back towards normal tone and loudness (about 1 dB louder).
- **A 200 ms beat after the apology.** A full stop alone gives Cartesia's normal sentence gap, which is what the agent already did. I listened to none, 150, 200 and 300 ms; 200 ms sounded natural without sounding staged. There's one beat per reply, never more.
- **No pause before the first word.** See "What I changed after testing" below.
- **No emotion tags** (`<emotion>`). The brief asks for slower, softer and a pause. Pace and volume deliver that, and emotion tags were an untested risk of sounding overdone.

### Moment B

- **Our own number-to-words function** (lakh, crore, paise), about 30 lines with a unit test per example. The `num2words` library would have added a new dependency.
- **Spelled "lakh", not "lac".** The voice says "lakh" correctly, and the real spelling keeps logs readable.
- **IDs in groups of 2–3** (`L N, 4 5 7, 2 2, 1 9`). Ten-digit phone numbers are read as 5 + 5.
- **One speed, 0.9, for amounts and IDs too.** Inside a soft reply they get no extra tags, because the whole reply is already at 0.9.
- **Every slowed span is closed with `ratio="1.0"`.** Testing showed an inline ratio replaces the agent's configured speed rather than multiplying it. So `1.0` is the safe way back to normal.

## Engine design and the four live-call rules

**Rule 1. Replies stream in small pieces, and anything we add can be split anywhere.**
- *How it is met:* The parser keeps a small held-back buffer. If a piece ends in something that might be the start of a marker (`[`, `[so`), an amount (`₹`, `Rs.`) or an ID (`LN`), it holds back only that tail, joins it to the next piece, and releases it once the next piece settles it. Everything else goes out immediately. bolna's chunker drops the space where it cuts a piece; the parser puts that space back when it joins two pieces, so history and the voice get exactly the spacing they get today.
- *Proof:* Unit tests for markers, amounts and IDs split at every point; the pipeline test feeds `[` and `soft ] I'm really sorry…` as separate pieces.

**Rule 2. The caller can cut in at any moment, and history keeps only what they heard.**
- *How it is met:* The marker and the tags never enter history, so whatever bolna trims to is clean text. While testing I found an existing bug: on web calls, the playback confirmations didn't carry the turn they belonged to (the phone handler did), so bolna couldn't find the interrupted reply and kept all of it, including the unheard part. I added those two fields, copying `telephony.py`. Phone calls were never affected.
- *Proof:* The pipeline interruption test; `tests/test_default_output_marks_carry_turn.py`; the interrupted-turn record below.

**Rule 3. Nothing that isn't speech is spoken, and nothing about tone shows up in transcripts.**
- *How it is met:* The marker is removed in TaskManager, before history. The tags are added in the synthesizer at the last step, in the text sent to the voice only. The parser also accepts `(soft)` and `*soft*`, in case the model writes the marker with other brackets, so those can't be read out as the word "soft". Tags go only to Cartesia's sonic-3 models, which were tested with them; any other voice gets plain words for numbers.
- *Proof:* A speech-to-text pass over every agent turn found no markup words; transcripts contain no marker or tag.

**Rule 4. The first word comes no later than it does today.**
- *How it is met:* Nothing waits for a whole sentence. The parser holds back at most a short tail of one piece, and the first piece of a reply goes to the voice in the same millisecond it arrives from the LLM (checked in the logs). The tags don't slow Cartesia down: 89–134 ms to first audio with or without them. There is no added silence before the first word.
- *Proof:* Latency table below.

A reply with no marker, amount or ID reaches the voice byte for byte as before, so there is no setting to turn the feature off. The rendering lives in the synthesizer (`StreamSynthesizer._render_delivery`, overridden in `CartesiaSynthesizer`), so each voice decides what it can handle.

## Tests

One command, from the repo root:

```
python -m pytest tests/test_delivery_numbers.py tests/test_delivery_parser.py tests/test_delivery_render.py tests/test_delivery_synthesizer_hook.py tests/test_delivery_pipeline.py tests/test_default_output_marks_carry_turn.py
```

84 tests pass. Two of them run through bolna's real pipeline, not helpers in isolation: a soft reply split across pieces (`[` then `soft ] I'm really sorry…`), and an interruption of that reply through the real output handler and `sync_history`. **Both fail on unchanged bolna.** The full suite passes 3809 tests; the 7 that fail also fail on unchanged bolna.

## Where I got stuck

- **The quickstart route gave wrong audio timing,** which would have broken the "what was heard" estimate. That's why the demo server uses the web-call path.
- **History kept the whole interrupted reply.** My first interrupted "before" call kept everything, including the amount the caller never heard. The log said `No pending marks … blind fallback; skipping trim`. Tracing it led to the web-call bug described under rule 2.
- **13 failures in the full test suite.** Six were mine: many bolna tests build TaskManager without running `__init__`, so my parser didn't exist there. The parser is now created on first use. The other 7 failed on unchanged bolna too; I checked that on a separate copy of the original code.
- **The final recordings hung.** The welcome came out silent, the caller waited forever, and bolna hung up after 30 s. The log showed no error, only Cartesia's "done" 34 ms after receiving the text. A temporary log line showed the real message: `402 Insufficient credits: requires 103 credits, you have 25`. bolna treats Cartesia's error message as a normal end of audio, so the error never appears in its log. A new API key fixed it.

## What I changed after testing

- **I removed the pause before a soft reply's first word.** My first design put 300 ms of silence before the apology, because it sounded right in a standalone clip. In the first real call, the soft reply's first word came about 160 ms later than before (2163 ms against 2006 ms). The caller already waits about 2 s every turn: about 1 s for the end of their speech to be detected and transcribed, about 0.8 s for the LLM, and about 0.2 s for the voice. That wait already works as a pause, and adding to it only slows down an already slow moment, which also breaks rule 4. I kept only the 200 ms beat after the apology, which comes after the first word.
- **I moved the beat to the start of the next piece.** When the apology was a complete piece on its own, the beat ended up as the last thing in a Cartesia message, and the measured gap came out shorter than intended. My listening test had always put the beat at the start of a message, and the parser now does the same whenever a sentence ends exactly at a piece boundary.
- **I made the parser put back the space bolna drops.** bolna's chunker cuts each piece at a space and throws that space away; history and the voices add it back later. Without handling that, joining a held-back tail to the next piece could glue two words together (`Rs.` + `8,500`).
- **Fixes from tracing the parser by hand:**
  - An ID was being split between its letters and its digits; the parser now holds from the earliest possible match.
  - A marker in the middle of a reply left a double space; it now remembers whether the text it released ended with a space.
  - Short ordinary words like "your" were held back as possible IDs; ID detection is now capital letters only.
- **The test caller now waits for words, not just audio.** Cartesia sends silence first when a reply begins with a break, and in one call the actual speech arrived about 3 s later. The caller took "audio, then silence" as the end of the reply and spoke its next line, so bolna, correctly, treated it as an interruption. A person waits for words, so the caller now counts only audible audio.
- **Each listening case runs 3 times.** The voice model never says the same text exactly the same way twice, so one sample couldn't settle small questions. Cases now run 3 times, and I compared the middle (median) value.

## Results: before and after

I recorded the same scripted call 3 times before and 3 times after. The submitted clips are the call from each side with the lowest total latency. The voice and the LLM vary a little from call to call, so latency below is the median of the 3 calls. Voice measurements are from the submitted clips, measured on the audio the caller actually heard (`demo/measure_prosody.py`, using word timings from Deepgram).

**How the agent sounds** (submitted clips):

| | Before | After |
|---|---|---|
| Hardship reply: words | "I am sorry to hear about your situation. Could you let me know a date that would work for you to make a payment?" | "I'm really sorry to hear that. There's no pressure to sort it out today and we can discuss options when you're ready." |
| Hardship reply: loudness | −13.5 dB, the same as the welcome | **−16.5 dB**, 2 dB softer than the welcome (−14.4 dB) |
| Hardship reply: pace | 4.35 words/s | **3.06 words/s** |
| Amount ₹1,24,500 | "one **rupee** twenty four thousand five hundred" | "**one lakh** twenty four thousand five hundred rupees" |
| Loan ID LN4572219 | one fast run | sent as `L N, 4 5 7, 2 2, 1 9`; that turn at 2.3 words/s against 2.89 |
| The reply after that | — | back to normal: −13.4 / −14.6 dB, 3.57 words/s |
| Markup heard in any turn | none | none |

**First-word latency**, from the end of the caller's line to the agent's first audible word, median of 3 calls:

| Turn | Before | After |
|---|---|---|
| Hardship | 2133 ms | **1908 ms** |
| Amount and ID | 1848 ms | 2488 ms (one call 1866 ms, two about 2.5 s) |
| Options (normal reply) | 1975 ms | 1966 ms |
| Interruption reply | 2390 ms | 1919 ms |
| Total of the 4 turns in the submitted clips | 7832 ms | 7688 ms |

The hardship reply, the one we slowed and softened, starts no later. The amount turn varied most, from 1.9 to 2.5 s across calls. The logs show each piece going to the voice in the same millisecond it arrives from the LLM, so the spread comes from before our code runs, mostly the LLM's reasoning time. Separate amount-only calls earlier gave medians of 1873 ms before and 1934 ms after, within run-to-run noise.

One measurement didn't work: the gap after the first sentence. Deepgram's word timings come in 80 ms steps, too coarse to see a 200 ms beat reliably. The beat was checked by ear instead, in the listening test.

## The interrupted turn

From a real call (`after_interrupt_run1`). The caller shares a hardship and asks how much is pending, and the agent starts a soft reply. After about 3.5 s the caller cuts in with "Wait, can I pay next week instead?"

| | Text |
|---|---|
| **1. What the LLM wrote, with the marker** | `[soft] I'm really sorry to hear about your job loss. The pending amount on your loan is ₹1,24,500.` |
| **2. What the voice was sent** (three pieces) | `<speed ratio="0.9"/><volume ratio="0.9"/>I'm really sorry to hear about` · `<speed ratio="0.9"/><volume ratio="0.9"/>your job loss.<break time="200ms"/> The pending amount on` · `<speed ratio="0.9"/><volume ratio="0.9"/>your loan is one lakh twenty-four thousand five hundred rupees.` |
| **3. What history kept** | `I'm really sorry to hear about your job` |
| **4. The transcript** | `I'm really sorry to hear about your job` |

How to read it:

- The marker appears only in line 1, and the tags only in line 2. History and the transcript are clean.
- The amount never reached the caller, and it isn't in history, so the agent won't assume the caller heard it.
- The audio the caller actually heard, transcribed separately, ran to "…your job loss. The pending amount on". bolna kept a little less than that. bolna doesn't know exactly which word was playing; it estimates by turning the share of audio played into a share of characters (here, 48% of the audio, aligned to 39 of 91 characters). Keeping slightly less than was heard is the safe direction, because the agent never assumes the caller heard something they didn't.
- Before my fix, on a web call, history in the same situation kept the whole reply, amount included.

I used the logs to trace what the LLM wrote, what the voice received, how bolna trimmed history, which code each server was running, and the Cartesia credit error.

## What's not solved yet, and what I would do next

- **The estimate of what was heard is rough, and slowed speech makes it rougher.** bolna assumes every character takes the same time to say. Our slowed amounts, IDs and the 200 ms beat take longer than average, so after an interruption bolna can drop a few words the caller did hear (as above). Next: Cartesia can return word timestamps; matching the played audio against those would give the exact last word heard.
- **Voices without streaming don't get any of this.** The rendering hooks into the streaming synthesizer, so voices that take one full request per reply (HTTP) still read raw digits. Next: call the same rendering in the base synthesizer.
- **Non-Cartesia voices get only half of it.** They get amounts and IDs as words, but no slower or softer delivery, because each voice has its own controls (for example SSML for Azure, or a speed setting for others). Next: a renderer per voice, using the same notes.
- **The marker depends on the LLM writing it correctly.** The parser accepts `[soft]`, `(soft)` and `*soft*`, and drops any other unknown word in square brackets. A spelling I didn't anticipate, such as `{soft}`, would be spoken. None was seen in any call. Next: count how often the marker is missing or misspelled over many calls, and widen the parser or tighten the prompt based on that.
- **The LLM decides alone when to be soft.** It could miss a hardship said indirectly. Next: test a wider set of hardship phrasings, including Hinglish.
- **Only one soft level.** Warmth and emotion (`<emotion>` tags) were left out on purpose; they're worth a careful listening test.

## How I used AI tools

I used Claude (Claude Code) as a pair programmer:

- understanding the problem statement and its edge cases;
- designing the plan;
- reading bolna's code paths with me;
- drafting the parser, the renderers and the tests;
- building the demo caller and the measurement scripts;
- writing these notes, choosing what to highlight, including the metrics observed during testing.

I ran every command myself and reviewed each change before keeping it. Checks I relied on rather than trusting the AI:

- the two pipeline tests had to fail on unchanged bolna;
- listening tests by ear for every speed, volume and pause value;
- a separate speech-to-text pass to confirm no markup was spoken;
- measured latency on real calls.

Where I overruled it or changed course:

- I removed the 300 ms pause before the first word after measuring that it made the first word later;
- I chose 200 ms for the beat by ear;
- I decided to keep the scope to these two moments rather than add emotion tags.

**Time spent:** about 6–7 hours on understanding, designing the approach, reviewing the implementation, and testing. Claude wrote the code drafts.

Full decision log, listening-test numbers and work log: [NOTES_WORKLOG.md](NOTES_WORKLOG.md)
