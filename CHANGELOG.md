# Changelog

## 0.2.0 - 2026-12-31

- Sicurezza nel flusso: principio VI della costituzione, `.claude/rules/security.md`, casi di abuso nel piano e nei test
- Subagent `security-reviewer`, richiesto dal gate quando cambiano file sensibili (`record-review --security`)
- Ricerca dei segreti nelle righe aggiunte: a ogni Edit e Write, a fine turno e in CI (`gate.py scan`)
- Audit delle dipendenze in `scripts/check`, dichiarato `SKIPPED` se lo strumento manca
- Corretto il rilevamento dei progetti .NET con un solo tipo di file
- La ricerca dei segreti a fine turno legge anche Markdown e specifiche, e solo le righe aggiunte nella sessione
- `SCAN_EXCLUDE` per i file che non possono contenere il commento `gate:allow-secret`
- Con uv l'audit usa il `pip-audit` bloccato nel progetto (`uv add --dev pip-audit`), in un ambiente separato con tutti i membri del workspace, gli extra e i gruppi
- `AUDIT_COMMANDS` in `scripts/check` per gli audit non rilevati: non sostituisce nulla. `AUDIT_DETECT=0` spegne quelli rilevati
- I test passano da 23 a 129

## 0.1.0 - 2026-12-28

- Sei subagent, le skill `bugfix`, `quality-gate` e `project-setup`
- Gate di fine turno (`.claude/hooks/gate.py`) con 23 test
- Spec Kit 1.5.1 con l'estensione `bug` e una costituzione iniziale
- `scripts/check`, CI, assegnazione automatica, modelli per issue e pull request
- Sito e materiale per i social
