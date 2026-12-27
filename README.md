# JARVIS

**English** | [Français](#français)

A voice assistant for Windows that you can interrupt, that remembers you, and that can use your
apps. Vision and a wake word come next.

Microphone → ElevenLabs transcription → OpenAI or OpenRouter → ElevenLabs voice → speakers, connected by
[Pipecat](https://github.com/pipecat-ai/pipecat). Speech and end-of-turn detection run locally.

## Set up

Needs Python 3.11 or newer. In PowerShell, from this folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If this folder is inside WSL, create the environment on the Windows drive instead, where it loads
much faster. `start.cmd` looks there too:

```powershell
py -m venv $env:LOCALAPPDATA\Jarvis\venv
```

Put your ElevenLabs key and your OpenAI key in `.env`. An OpenRouter key (`sk-or-...`) also works
as `OPENAI_API_KEY`: JARVIS then uses `openrouter/free`, which picks a free model at random for
each reply. Set `OPENAI_MODEL` to choose one. Then test the keys:

```powershell
.venv\Scripts\python -m jarvis --check
```

The check makes one tiny paid request to each service.

## Talk

Double-click `start.cmd`, or run:

```powershell
.venv\Scripts\python -m jarvis
```

Use headphones. There is no echo cancellation, so on speakers JARVIS can hear and interrupt
itself. Press Ctrl+C to quit.

**While JARVIS is running, everything the microphone picks up is streamed to ElevenLabs**, which
also uses your credits. It stops by itself after 5 minutes without conversation.

## Options

| Command | Use |
|---|---|
| `--check` | Test the keys, models, voice and audio devices |
| `--devices` | List microphones and speakers |
| `--memory` | Show what JARVIS remembers |
| `--forget F2 C5` | Forget those facts or conversations |
| `--forget-everything` | Erase the whole memory |
| `--debug` | Show detailed logs, including what is said |

Models, voice, devices and the idle limit are set in `.env`. JARVIS's personality is
`SYSTEM_PROMPT` in `jarvis/conversation.py`.

## Computer control

JARVIS can open apps and websites, read the active window, click, type, press keys and scroll.
Code, not the model, decides when it must ask you first:

| Action | Approval |
|---|---|
| Opening apps, reading, scrolling, volume and media keys | None |
| Opening a website | None, until JARVIS has read a window. Then once per site |
| Clicking and typing | One "yes" per app and conversation |
| Pressing Enter, most shortcuts, unnamed buttons, terminals, and buttons that look like send, delete, buy, install or confirm | Every time |

Answer out loud with a plain "yes" or "no". Anything else, or 45 seconds of silence, counts as no.
Talk over JARVIS to stop it. The risky buttons are recognised by their names in English and French,
so an unusual name can slip through: watch what it does in apps you have approved.

It never types into password fields, cannot see images, and cannot control apps running as
administrator. **What JARVIS reads in the active window is sent to OpenAI or OpenRouter.** Set
`JARVIS_COMPUTER_CONTROL=off` in `.env` to turn all of this off.

## Memory

JARVIS keeps facts about you and summaries of past conversations in
`%LOCALAPPDATA%\Jarvis\memory.db` on this computer. When you quit, one model request turns the conversation into a summary and new facts,
and the word-for-word transcript is deleted. If that fails, the transcript is kept for next time.

You can say "remember that..." or "forget that..." and it takes effect when the conversation
ends. Check with `--memory` when it matters, since the model decides what to delete. The facts, the last 10 summaries and any unsummarised lines are part of JARVIS's
instructions, so they are sent to OpenAI or OpenRouter with every reply. The file is not encrypted.

## Tests

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

They need no keys, microphone or speakers.

## License

[MIT](LICENSE)

---

# Français

[English](#jarvis) | **Français**

Un assistant vocal pour Windows que l'on peut interrompre, qui se souvient de vous et qui sait
utiliser vos applications. La vision et le mot d'activation viendront ensuite.

Microphone → transcription ElevenLabs → OpenAI ou OpenRouter → voix ElevenLabs → haut-parleurs, le
tout relié par [Pipecat](https://github.com/pipecat-ai/pipecat). La détection de la parole et de la
fin de vos phrases se fait sur votre ordinateur.

## Installation

Il faut Python 3.11 ou plus récent. Dans PowerShell, depuis ce dossier :

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Si ce dossier se trouve dans WSL, créez plutôt l'environnement sur le disque Windows, où il se
charge bien plus vite. `start.cmd` le cherche aussi à cet endroit :

```powershell
py -m venv $env:LOCALAPPDATA\Jarvis\venv
```

Mettez votre clé ElevenLabs et votre clé OpenAI dans `.env`. Une clé OpenRouter (`sk-or-...`)
fonctionne aussi comme `OPENAI_API_KEY` : JARVIS utilise alors `openrouter/free`, qui choisit au
hasard un modèle gratuit pour chaque réponse. Pour en choisir un vous-même, renseignez
`OPENAI_MODEL`. Testez ensuite les clés :

```powershell
.venv\Scripts\python -m jarvis --check
```

Ce test envoie une toute petite requête payante à chaque service.

## Parler avec JARVIS

Double-cliquez sur `start.cmd`, ou lancez :

```powershell
.venv\Scripts\python -m jarvis
```

Utilisez un casque. Il n'y a pas d'annulation d'écho : sur des haut-parleurs, JARVIS peut
s'entendre et s'interrompre lui-même. Appuyez sur Ctrl+C pour quitter.

**Tant que JARVIS est lancé, tout ce que capte le microphone est envoyé à ElevenLabs**, ce qui
consomme aussi vos crédits. Il s'arrête de lui-même après 5 minutes sans conversation.

## Options de lancement

| Commande | Utilité |
|---|---|
| `--check` | Tester les clés, les modèles, la voix et les appareils audio |
| `--devices` | Lister les microphones et les haut-parleurs |
| `--memory` | Afficher ce dont JARVIS se souvient |
| `--forget F2 C5` | Oublier ces faits ou ces conversations |
| `--forget-everything` | Effacer toute la mémoire |
| `--debug` | Afficher des journaux détaillés, y compris ce qui est dit |

Les modèles, la voix, les appareils et la durée d'inactivité se règlent dans `.env`. La
personnalité de JARVIS est définie par `SYSTEM_PROMPT` dans `jarvis/conversation.py`.

## Contrôle de l'ordinateur

JARVIS peut ouvrir des applications et des sites web, lire la fenêtre active, cliquer, taper du
texte, appuyer sur des touches et faire défiler. C'est le code, et non le modèle, qui décide quand
il doit d'abord vous demander :

| Action | Autorisation |
|---|---|
| Ouvrir une application, lire, faire défiler, touches de volume et multimédia | Aucune |
| Ouvrir un site web | Aucune tant que JARVIS n'a pas lu de fenêtre, puis une fois par site |
| Cliquer et taper du texte | Un « oui » par application et par conversation |
| Appuyer sur Entrée, la plupart des raccourcis, les boutons sans nom, les terminaux et les boutons du type envoyer, supprimer, acheter, installer ou confirmer | À chaque fois |

Répondez à voix haute par un simple « oui » ou « non ». Toute autre réponse, ou 45 secondes de
silence, vaut un non. Parlez par-dessus JARVIS pour l'arrêter. Les boutons à risque sont reconnus à
leur nom, en anglais et en français : un nom inhabituel peut passer entre les mailles du filet,
alors gardez un œil sur ce qu'il fait dans les applications que vous avez autorisées.

Il ne tape jamais dans les champs de mot de passe, ne voit pas les images et ne peut pas contrôler
les applications lancées en tant qu'administrateur. **Ce que JARVIS lit dans la fenêtre active est
envoyé à OpenAI ou à OpenRouter.** Pour tout désactiver, mettez `JARVIS_COMPUTER_CONTROL=off` dans
`.env`.

## Mémoire

JARVIS conserve des faits vous concernant et des résumés de vos conversations dans
`%LOCALAPPDATA%\Jarvis\memory.db`, sur cet ordinateur. Quand vous quittez, une seule requête au
modèle transforme la conversation en un résumé et de nouveaux faits, puis la transcription mot à mot
est supprimée. En cas d'échec, elle est gardée pour la fois suivante.

Vous pouvez dire « souviens-toi que... » ou « oublie que... » : c'est pris en compte à la fin de la
conversation. Vérifiez avec `--memory` quand c'est important, car c'est le modèle qui décide quoi
supprimer. Les faits, les 10 derniers résumés et les échanges pas encore résumés font partie des
instructions de JARVIS : ils sont donc envoyés à OpenAI ou à OpenRouter à chaque réponse. Le fichier
n'est pas chiffré.

## Lancer les tests

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

Ils ne nécessitent ni clés, ni microphone, ni haut-parleurs.

## Licence

[MIT](LICENSE)
