# Sicurezza

Segnala una vulnerabilità in privato, da **Security → Report a vulnerability** in questo repository. Non aprire una issue pubblica.

Da sapere prima di usare il template:

- Gli hook in `.claude/settings.json` eseguono codice sul tuo computer. Leggili prima di accettare la fiducia per la cartella, anche nelle pull request altrui.
- Il gate esegue `scripts/check`, quindi il codice del ramo su cui lavori. Non aprire con Claude Code un ramo di cui non ti fidi.
- I limiti di modifica degli agenti valgono per gli strumenti Edit e Write, non per i comandi di shell. Non sono una sandbox.
