# Sicurezza

Segnala una vulnerabilità in privato, da **Security → Report a vulnerability** in questo repository. Non aprire una issue pubblica.

Da sapere prima di usare il template:

- Gli hook in `.claude/settings.json` eseguono codice sul tuo computer. Leggili prima di accettare la fiducia per la cartella, anche nelle pull request altrui.
- Il gate esegue `scripts/check`, quindi il codice del ramo su cui lavori. Non aprire con Claude Code un ramo di cui non ti fidi.
- La ricerca dei segreti (`gate.py scan`) riconosce i formati più comuni con delle espressioni regolari. Non li conosce tutti e non legge la storia di git: sul server affiancale la scansione dei segreti di GitHub o uno strumento dedicato.
- L'audit delle dipendenze in `scripts/check` parte solo se lo strumento è installato. Quando manca, l'uscita dice `SKIPPED`: non vuol dire che le dipendenze sono a posto.
- La revisione di sicurezza la fa un modello. Riduce gli errori, non sostituisce una verifica fatta da persone per il codice che protegge dati o denaro.
- I limiti di modifica degli agenti valgono per gli strumenti Edit e Write, non per i comandi di shell. Non sono una sandbox.
