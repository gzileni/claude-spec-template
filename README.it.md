<div align="center">

**Italiano** · [English](README.md)

# claude-spec-template

**Chi corregge il bug non si dà ragione da solo.**

Template di repository per [Claude Code](https://code.claude.com/docs) e [Spec Kit](https://github.com/github/spec-kit), con subagent dedicati a debug, test, correzione e revisione.

[![check](https://github.com/gzileni/claude-spec-template/actions/workflows/check.yml/badge.svg)](https://github.com/gzileni/claude-spec-template/actions/workflows/check.yml)
[![licenza MIT](https://img.shields.io/badge/licenza-MIT-black)](LICENSE)
[![Spec Kit 1.5.1](https://img.shields.io/badge/Spec%20Kit-1.5.1-00853f)](https://github.com/github/spec-kit)

[Sito](https://gzileni.github.io/claude-spec-template/it/) · [Articolo](https://agentengineering.it/blog/chi-corregge-il-bug-claude-spec-template/) · [Usa il template](https://github.com/gzileni/claude-spec-template/generate) · [Segnala un problema](https://github.com/gzileni/claude-spec-template/issues)

<a href="https://agentengineering.it/videos/claude-spec-template-it.mp4"><img src="site/video-play-it.jpg" alt="Guarda il video: il percorso di un bug, dalla causa al test rosso, correzione, controllo, tre revisori in parallelo, verifica, fatto" width="820"></a>

[Guarda il video](https://agentengineering.it/videos/claude-spec-template-it.mp4) (85 secondi, senza audio)

</div>

## Indice

[Il problema](#il-problema) · [La logica](#la-logica) · [Per iniziare](#per-iniziare) · [Che cosa parte da solo](#che-cosa-parte-da-solo) · [I subagent](#i-subagent) · [Il flusso di un bug](#il-flusso-di-un-bug) · [Il gate](#il-gate) · [La revisione](#la-revisione) · [Le specifiche](#le-specifiche) · [Personalizzare](#personalizzare) · [Problemi comuni](#problemi-comuni) · [Limiti](#limiti) · [Struttura](#struttura)

## Il problema

Un agente che scrive la correzione, scrive il test e poi giudica il proprio lavoro tende a confermarsi. Questo template separa i ruoli, e affida a un hook la parte che non deve dipendere dal modello: eseguire i test.

Già provato su progetti veri.

## La logica

```mermaid
flowchart LR
  U([La tua richiesta]) --> C[CLAUDE.md<br/>sceglie la strada]
  C -- errore --> B[bugfix<br/>causa, test, correzione]
  C -- funzione nuova --> S[Spec Kit<br/>specifica, piano, codice]
  C -- modifica piccola --> P[correzione diretta]
  C -- domanda --> R([Risposta])
  B & S & P --> G{Gate<br/>test, poi revisione}
  G -- manca qualcosa --> C
  G -- passa --> D([Fatto])
  G -. errore che può ripetersi .-> M[(review-context.md)]
  M -.-> B & G
```

- **Una frase in ingresso**: `CLAUDE.md` smista la richiesta.
- **Ognuno al suo posto**: le procedure sono in `.claude/skills/`, i ruoli e i loro limiti in `.claude/agents/`.
- **Un'unica uscita**: il codice cambiato passa dal gate, qualunque strada abbia preso. `scripts/check` è l'unica definizione di «passa».
- **Una memoria**: gli errori che possono ripetersi finiscono in `.claude/review-context.md`, che investigatore e revisori rileggono.

## Per iniziare

Servono `git`, `python3` 3.9 o successivo, la [CLI di GitHub](https://cli.github.com) e Claude Code.

```bash
gh repo create mio-progetto --template gzileni/claude-spec-template --private --clone
cd mio-progetto
claude "/project-setup API ordini, FastAPI"
```

Alla prima apertura accetta la richiesta di fiducia per la cartella, dopo aver letto `.claude/settings.json`. `/project-setup` compila `CLAUDE.md`, configura `scripts/check`, toglie sito e materiale di questo template e verifica che il gate funzioni.

**Progetto esistente.** Copia `.claude/`, `.specify/`, `scripts/check`, `tests/template/` e `CLAUDE.md`. Se hai già `CLAUDE.md` o `.claude/settings.json`, uniscili a mano. Aggiungi `.claude/state/` al `.gitignore` ed esegui `/project-setup`.

## Che cosa parte da solo

| Tu scrivi | Parte |
|---|---|
| «Il login dà 500 dopo il refresh» | `bugfix`: diagnosi, test che fallisce, correzione, verifica, revisione |
| «Aggiungi l'export in CSV» | Spec Kit: specifica, piano, task, poi codice con i test scritti prima |
| Qualsiasi modifica al codice | Il gate: `scripts/check`, poi una revisione di quel codice |
| Una domanda | Una risposta, senza flussi |

L'automatismo ha due livelli, con garanzie diverse:

1. **Istruzioni** (`CLAUDE.md`, descrizioni di skill e agenti). È il modello a scegliere il flusso, quindi può sbagliare. Puoi sempre scrivere tu `/bugfix` o `/quality-gate`.
2. **Hook** (`.claude/settings.json`). Li esegue Claude Code, qualunque cosa abbia deciso il modello.

## I subagent

| Agente | Compito | Può modificare | Modello |
|---|---|---|---|
| [`bug-investigator`](.claude/agents/bug-investigator.md) | Trova la causa e scarta le ipotesi con prove | `.specify/bugs/` | opus |
| [`test-writer`](.claude/agents/test-writer.md) | Scrive il test che fallisce, o copre una specifica | Solo i test | sonnet |
| [`bug-fixer`](.claude/agents/bug-fixer.md) | Applica la correzione minima | Tutto tranne test e gate | sonnet |
| [`test-runner`](.claude/agents/test-runner.md) | Esegue i test e riassume i fallimenti | Niente | haiku |
| [`code-reviewer`](.claude/agents/code-reviewer.md) | Rivede il diff senza vedere gli altri | Niente | vari |
| [`review-aggregator`](.claude/agents/review-aggregator.md) | Controlla ogni segnalazione nel codice | Niente | opus |

Un hook su Edit e Write applica i limiti dei primi tre. Gli altri non hanno strumenti di modifica.

## Il flusso di un bug

```mermaid
flowchart LR
  B([Segnalazione]) --> I[bug-investigator<br/>causa con prove]
  I --> T[test-writer<br/>test che fallisce]
  T -- "il test passa: diagnosi errata" --> I
  T --> F[bug-fixer<br/>correzione minima]
  F -- "due tentativi falliti" --> I
  F --> V[test-runner<br/>scripts/check]
  V --> R1[revisore opus] & R2[revisore sonnet] & R3[revisore haiku]
  R1 & R2 & R3 --> A[review-aggregator<br/>verifica nel codice]
  A -- "difetto confermato" --> F
  A --> D([Fatto])
```

Ogni bug lascia tre file in `.specify/bugs/<slug>/`: `assessment.md`, `fix.md` e `test.md`. Se l'errore può ripetersi, una riga finisce in [`.claude/review-context.md`](.claude/review-context.md), che investigatore e revisori leggono ogni volta.

Per gli errori evidenti, come un refuso o un import mancante, c'è una scorciatoia: correzione diretta, poi il gate.

## Il gate

```mermaid
flowchart TD
  S([Fine turno]) --> C{Codice cambiato<br/>in questa sessione?}
  C -- no --> OK([Chiude])
  C -- sì --> K{scripts/check passa?}
  K -- no --> W[Claude riceve l'errore e continua]
  K -- sì --> R{Revisione registrata<br/>per questo codice?}
  R -- no --> Q[Claude esegue quality-gate]
  R -- "sì, ma con difetti aperti" --> W
  R -- sì --> OK
  W & Q --> S
```

- **Non scatta** per file Markdown e specifiche, per modifiche che c'erano già all'apertura, o mentre dei subagent stanno lavorando.
- **L'impronta** dipende dal contenuto dei file. Un commit non la cambia, una modifica sì.
- **Nessun test da eseguire** non vale come successo.
- **Dopo 5 blocchi** si arrende e ti avvisa che il controllo non è passato.
- **Se Claude deve chiederti qualcosa** a metà lavoro può rinviare il gate, e vedi il motivo.

```bash
python3 .claude/hooks/gate.py status   # a che punto è il codice attuale
CLAUDE_GATE=off claude                 # una sessione senza gate
```

## La revisione

Segue l'articolo di GitHub [More agents, fewer blind spots](https://blog.github.com/ai-and-ml/github-copilot/more-agents-fewer-blind-spots-inside-github-copilot-code-review/): più revisori indipendenti, stesso prompt, modelli diversi. Poi un aggregatore che verifica le segnalazioni nel codice, invece di contare i voti.

| Livello | Quando | Revisori |
|---|---|---|
| lite | fino a 60 righe, niente di sensibile | opus, sonnet |
| balanced | oltre 60 righe, o file sensibili | opus, sonnet, haiku |
| max | oltre 800 righe, o oltre 200 con file sensibili | opus ×2, sonnet ×2, fable |

Sono sensibili i percorsi che riguardano, per esempio, login, segreti, pagamenti, migrazioni e infrastruttura. Dopo una correzione si rivede solo la differenza.

**In che cosa è diverso dall'articolo.** GitHub combina modelli di fornitori diversi, qui sono tutti Claude e probabilmente hanno più punti ciechi in comune. L'articolo tratta solo la revisione: il flusso di debug, test e correzione è una scelta di questo template. Le soglie sono valori di partenza, non misurati.

## Le specifiche

[Spec Kit](https://github.com/github/spec-kit) 1.5.1 è incluso, con l'estensione `bug`:

`/speckit-specify` → `/speckit-clarify` → `/speckit-plan` → `/speckit-tasks` → `/speckit-analyze` → `/speckit-implement` → `/speckit-converge`

La [costituzione](.specify/memory/constitution.md) parte con cinque principi: test obbligatori, causa prima della correzione, verifica indipendente, semplicità, resoconti onesti. Nei modelli originali i test sono facoltativi, qui no. Per cambiarla: `/speckit-constitution`.

Per aggiornare Spec Kit, in un ramo a parte:

```bash
uvx --from git+https://github.com/github/spec-kit.git@<versione> specify init --here --force --integration claude --script sh
```

Poi controlla il diff, soprattutto la costituzione.

## Personalizzare

| Che cosa | Dove |
|---|---|
| Comandi di lint e test | `COMMANDS` in `scripts/check`. Se è vuoto riconosce Make, npm/pnpm/yarn, Python, .NET, Go e Rust |
| Soglie, file sensibili, percorsi dei test | in cima a `.claude/hooks/gate.py` |
| Convenzioni, eccezioni accettate, errori già visti | `.claude/review-context.md` |
| Regole per una sola area | `.claude/rules/<area>.md` con `paths:` |
| Modello di un agente | `model:` in `.claude/agents/<nome>.md`. Per i revisori, la tabella in `quality-gate` |
| Permessi | `.claude/settings.json` |

Tieni `CLAUDE.md` breve: la documentazione di Claude Code consiglia meno di 200 righe.

Il repository include anche CI (`check.yml`), assegnazione automatica di issue e pull request al proprietario, Dependabot e i modelli per issue e pull request.

## Problemi comuni

**Il gate non parte.** Controlla di aver accettato la fiducia per la cartella, che `python3` sia nel `PATH` e che `/hooks` elenchi gli hook.

**«scripts/check found nothing to run».** Nessuno stack riconosciuto nella cartella principale: compila `COMMANDS`.

**I test sono lenti.** L'esecuzione si ferma dopo 14 minuti (`CHECK_TIMEOUT`). In `scripts/check` metti una suite veloce, e lascia quella completa alla CI.

**Consuma troppi token.** Alza `LITE_LINES`, o usa `CLAUDE_GATE=off` quando fai prove.

**Un revisore insiste su una scelta voluta.** Scrivila tra le eccezioni in `.claude/review-context.md`.

## Limiti

- È già provato su progetti veri, ma non ci sono numeri pubblicati su bug trovati o tempo risparmiato. I 23 test coprono il gate e la coerenza dei file, non il comportamento degli agenti.
- L'hook verifica che una revisione sia stata registrata per quel codice, con abbastanza revisori. Non sa se è stata fatta bene.
- I limiti di modifica non valgono per i comandi di shell: riducono gli errori, non sono una sandbox. Vedi [SECURITY.md](SECURITY.md).
- Per una garanzia vera, rendi obbligatorio il controllo `check` nella protezione del ramo.

## Struttura

```
CLAUDE.md                    regole e smistamento del lavoro
.claude/
  agents/                    i sei subagent
  skills/                    bugfix, quality-gate, project-setup, speckit-*
  hooks/gate.py              il gate
  rules/testing.md           regole caricate solo con i file di test
  review-context.md          convenzioni, eccezioni, errori già visti
  settings.json              hook e permessi
.specify/                    Spec Kit: costituzione, modelli, script, bugs/
.github/                     CI, assegnazione, modelli, Dependabot
scripts/check                l'unica definizione di «passa»
tests/template/              i test del gate
site/, docs/social-kit.md    il sito e i testi per condividerlo
```

## Contribuire e licenza

Leggi [CONTRIBUTING.md](CONTRIBUTING.md). Il template ha licenza [MIT](LICENSE). Spec Kit è di GitHub, licenza MIT ([testo](.specify/LICENSE-spec-kit)). Il font del sito è [Figtree](https://github.com/erikdkennedy/figtree), licenza OFL.

Progetto indipendente, non affiliato ad Anthropic o GitHub.
