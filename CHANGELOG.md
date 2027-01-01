# Changelog

## Non rilasciato

- Revisori di dominio: `DOMAIN_REVIEWERS` in `gate.py` associa un agente del progetto ai file che lo richiedono. `plan` li elenca in `domain`, e `record-review` rifiuta senza `--domain <agente>` per ciascuno
- `CLAUDE.md`: sezione **Scope** (ciò che l'agente non deve mai fare, e l'obbligo di dirlo se è successo), le specifiche consegnate non si modificano, un documento da rivedere si mostra e non si nomina soltanto, si dice ciò che non è stato provato
- Skill `release`: prepara una versione e si ferma prima di commit, tag e push
- `speckit-specify`, `speckit-plan` e `speckit-tasks` mostrano il documento da rivedere come pagina o nella risposta
- Il Markdown che istruisce gli agenti (`CLAUDE.md`, `.claude/agents`, `.claude/skills`, `.claude/rules`, `.claude/review-context.md`, e in `.specify/` costituzione, modelli, preset, estensioni, integrazioni, script e workflow; lo stato che Spec Kit scrive è ignorato da git) è rivisto come il codice (`INCLUDE` in `gate.py`) ed è sensibile, come `scripts/check`
- `plan` scrive il diff in un file (`diff_file`) per i revisori senza shell, e `diff_command` confronta due alberi con i soli file da rivedere: vale per ogni nome di file e per qualunque numero di file
- I nomi di file con accenti o spazi sono riconosciuti; un controllo che non termina viene fermato con tutto ciò che ha avviato; l'output di `scripts/check` è marcato come dato; `bug-fixer` non può modificare CI e Makefile
- Negati `git … --output` e `git … --no-index`, che le regole di sola lettura avrebbero approvato
- Tolta da `settings.json` la regola che approvava ogni `git diff`, anche con percorsi fuori dal repository: ora decidono i controlli di Claude Code, che può ancora eseguire senza conferma i diff di sola lettura dentro il repository
- Tolta anche la regola che approvava ogni `git blame`: con `--contents` mostra il contenuto di un file a scelta
- Il gate non tace più quando git fallisce, mostra ai revisori ogni file anche se il nome somiglia a un pattern di git, e ferma `scripts/check` anche quando l'hook è interrotto, pure mentre lo sta avviando. Un segnale ignorato da chi avvia l'hook (`nohup`) resta ignorato
- I diff scritti da `plan` si cancellano dopo 30 giorni
- Nelle skill `quality-gate` e `bugfix` la lezione in `review-context.md` si scrive prima dell'ultima revisione, che così la comprende
- Il Markdown che istruisce gli agenti è riconosciuto anche con maiuscole diverse (`.claude/Skills`, `claude.md`), e i README dicono che fa scattare il gate
- I test passano da 129 a 164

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
