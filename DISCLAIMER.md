# Disclaimer and legal notice

**This is not legal advice.** It is a plain statement of what this project is,
what it does, and the risks you take by using or redistributing it. If you intend
to build a business on it, ship it commercially, or you are unsure about your own
situation, talk to a lawyer qualified in your jurisdiction.

## 1. Not affiliated with Wispr AI

Wispr Flow for Linux ("the Software") is an independent, unofficial, community
project. It is not produced, endorsed, sponsored, certified, or supported by
Wispr AI, the makers of Wispr Flow, and it is not part of their product line.
Nobody at Wispr AI has reviewed this code. Do not ask them for support with it.

"Wispr", "Wispr Flow" and the Flow logo are trademarks or registered trademarks
of Wispr AI. They are used in this repository only in their descriptive,
nominative sense — to say what the Software interoperates with and which accounts
it works with. No trademark licence, brand licence, or permission of any kind is
granted, and none should be inferred. See [NOTICE.md](NOTICE.md).

## 2. What the Software actually does

So that nobody is surprised later:

- It signs a user in to **their own** Wispr Flow account through Wispr's own
  device-code flow, in the user's own browser. It never asks for a password and
  stores only the resulting session token, owner-readable (`0600`).
- It sends recorded audio to `api.wisprflow.ai` and receives the transcribed,
  formatted text, the same way Wispr's own desktop applications do.
- Because that API has no Linux platform value, the client identifies itself as
  the **Windows desktop build** (`platform: "desktop_windows"`) and reports the
  desktop app version. This is done for interoperability — to have a working
  client on a platform Wispr does not ship — and it is disclosed here on purpose.
  It is not an attempt to hide anything, bypass a payment, or reach data the
  account holder could not otherwise reach.
- With the optional `whispercpp` engine, transcription runs entirely on the local
  machine and no audio is sent to Wispr at all.

The Software contains no Wispr AI code, binaries, models, or other proprietary
material. It was written independently, against the observable behaviour of the
public web client and the desktop application's network traffic. It contains no
circumvention of a technical protection measure: it does not break encryption,
crack licence checks, forge signatures, or unlock paid features that the account
does not already have.

## 3. Terms of service and account risk — read this

Wispr Flow's terms of service are between you and Wispr AI. They are likely to
restrict automated access, reverse engineering, and the use of unofficial clients.
**Using this Software may breach those terms.** The realistic consequences are
civil and contractual, not criminal:

- your account being limited, suspended, or terminated;
- the private API changing or blocking this client without notice;
- deletion or loss of data held in your account.

You accept that risk when you sign in. Use only an account you own and are
entitled to use. Do not use the Software to access someone else's account, to
resell or rebrand Wispr's service, to meter it out to third parties, or to avoid
paying for a plan.

## 4. No warranty

The Software is provided **"as is"**, without warranty of any kind, express or
implied, including but not limited to the warranties of merchantability, fitness
for a particular purpose, title and non-infringement. It may lose your audio,
insert the wrong text into the wrong window, fail mid-sentence, or stop working
the day Wispr changes an endpoint. Do not rely on it where a mistake is
expensive: medical, legal, financial, emergency, or safety-critical use.

## 5. Limitation of liability

To the maximum extent permitted by applicable law, the authors and contributors
are not liable for any claim, damages or other liability — whether in contract,
tort, or otherwise — arising from, out of, or in connection with the Software or
its use: lost data, lost profits, account suspension, service interruption, or
anything else. Where liability cannot be excluded, it is limited to the amount you
paid for the Software, which is zero.

Some jurisdictions do not allow the exclusion of certain warranties or the
limitation of certain liabilities, so parts of sections 4 and 5 may not apply to
you. Nothing here limits liability for fraud or for anything else that cannot
lawfully be limited.

## 6. Your responsibilities

By using, forking, or redistributing the Software you agree that you are
responsible for:

- complying with Wispr Flow's terms of service and with local law;
- the account you sign in with and everything done through it;
- the audio, text and clipboard content you process with it, including other
  people's voices and personal data — recording a meeting may require everyone's
  consent where you live;
- keeping your own copies, backups, and secrets safe;
- telling your own users, if you redistribute it, that it is unofficial and that
  these risks exist.

## 7. Privacy summary

- Session tokens live in `~/.config/whispr/auth.json` with mode `0600`.
- Dictation audio is held in memory; it is written to disk only if you enable
  `history.keep_audio`.
- Local history is a SQLite file of text only.
- With the default engine, audio and text go to Wispr Flow exactly as their own
  client sends them, and appear in your account when sharing is enabled.
- With `stt.backend = "whispercpp"`, nothing is sent anywhere; the model runs on
  your machine.
- The optional LLM polish pass (off by default, local engines only) sends text to
  whichever OpenAI-compatible endpoint you configure.

## 8. Takedown and good-faith policy

This project exists because a Linux client does not. If you are Wispr AI and you
object to anything here — a name, an asset, a request shape — open an issue on
the repository or contact the maintainer through it, and the maintainer will
respond in good faith: rename or remove assets, change or remove endpoints, or
take the project down, without requiring a formal process first. The same goes
for any rights-holder: no DMCA notice is needed for a conversation.

If a formal notice is unavoidable, send it to the repository's issue tracker and
it will be actioned promptly. Deliberately filing a false or abusive notice is
not something this project will cooperate with.

## 9. No legal advice, no guarantee of legality

Nothing in this repository is legal advice, and publishing it is not a statement
that using it is lawful everywhere. Reverse engineering for interoperability has
protections in some jurisdictions (for example the interoperability carve-outs in
EU software directives and US fair-use case law) and is restricted in others; the
contract in Wispr Flow's terms may bind you regardless. If the stakes matter to
you, get advice.

## 10. Changes

These terms may be updated as the project changes; the version in the repository
at the time you use the Software is the one that applies.
