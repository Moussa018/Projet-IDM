# metagen

Système multi-agents qui transforme la description textuelle d'un domaine en métamodèle Ecore,
contraintes OCL, modèle instance conforme et justifications. Sujet : [Projet IDM (1).md](<Projet IDM (1).md>).

## Installation

Python 3.10 ou plus.

```
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
```

Créer une clé gratuite sur https://console.groq.com/keys et la coller dans `.env` (`GROQ_API_KEY=...`).
Ce fichier est ignoré par git. `metagen demo`, `metagen valider` et les tests fonctionnent sans clé.

## Utilisation

```
metagen demo                                          # boucle complète avec un LLM simulé
metagen generer corpus/clinique/description.md        # appelle le LLM
metagen valider sorties/demo/conception.json          # validation seule
metagen evaluer --domaines clinique --repetitions 1   # petit essai avant la campagne complète
metagen evaluer --repetitions 3                       # relancer la même commande pour reprendre
pytest
```

Options du LLM : `--modele`, `--effort`, `--tpm`, `--corrections`, `--critiques`. Modèles prévus :
`openai/gpt-oss-120b` (défaut), `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`.

### Quotas gratuits de Groq

Relevés le 2026-12-26, par modèle : 8 000 tokens/minute, 200 000 tokens/jour, 10 requêtes/minute,
100 requêtes/jour. Les limites réelles du compte sont sur https://console.groq.com/settings/limits. Elles
s'appliquent à l'organisation : créer plusieurs clés ne les augmente pas.

- Une requête, réponse comprise, doit tenir dans 8 000 tokens, d'où le format compact de `wire.py`.
- Le programme attend de lui-même quand la limite par minute est atteinte.
- Quand le quota du jour est épuisé, la campagne s'arrête proprement ; la même commande la reprend.

## Architecture

```
Analyste -> Concepteur -> Validateur --valide--> Critique --rien de majeur--> fin
                ^             | erreurs             | défauts majeurs
                +-------------+---------------------+
```

| Agent | Nature | Rôle |
|---|---|---|
| Analyste | LLM | concepts, extraits justificatifs, règles métier, ambiguïtés |
| Concepteur | LLM | métamodèle, OCL, instance, justifications ; corrige selon les retours |
| Validateur | **outillé, sans LLM** | structure Ecore, aller-retour XMI, OCL typé, conformité, évaluation des contraintes |
| Critique | LLM | défauts de modélisation et refactorings, à partir du texte et des alertes outillées |

Les agents remplissent un schéma JSON imposé, au format compact de `wire.py`, et le code construit le XMI. Si un refactoring demandé par
le Critique casse le modèle sans réparation possible, la dernière version valide est conservée.

| Fichier (`src/metagen/`) | Contenu |
|---|---|
| `schemas.py` | structures échangées entre agents |
| `wire.py` | format compact échangé avec le LLM |
| `ecore.py` | passerelle vers PyEcore |
| `ocl.py` | moteur OCL : syntaxe, typage, évaluation |
| `validator.py` | agent Validateur |
| `prompts.py`, `llm.py` | consignes, appels à Groq, quotas, mesure des tokens |
| `pipeline.py` | graphe LangGraph et baselines |
| `metrics.py`, `evaluation.py` | précision/rappel/F1, campagne, grille de Likert |

## Évaluation

Systèmes comparés : `multi-agents`, `sans-critique` (ablation), `few-shot`, `zero-shot`. Tous partagent les
mêmes règles de conception, le même schéma de sortie et le même validateur. L'exemple few-shot (un festival)
est hors corpus.

Une campagne écrit dans `sorties/evaluation-<modèle>/` :

- `resultats.csv` (une ligne par exécution) et `synthese.md` (moyennes par système) ;
- `evaluation_humaine/` : modèles anonymisés et `grille.csv` à noter de 1 à 5. Ne pas donner
  `cle_anonymat.json` aux évaluateurs.

Le temps mesuré exclut l'attente due aux quotas. Le coût est un équivalent au tarif payant de Groq.
Les conventions d'appariement des métriques sont décrites en tête de `metrics.py`.

## Limites connues

- **Références du corpus** : première version, à relire et valider par l'équipe avant toute mesure. Elles
  ne contiennent que la structure, pas de contraintes OCL de référence.
- **OCL** : sous-ensemble du langage (liste en tête de `ocl.py`), sans contrôle croisé avec Eclipse OCL.
  La comparaison des `EDate` est une extension qu'Eclipse OCL peut refuser.
- **Métriques** : l'appariement repose sur les noms ; un synonyme (« Client » et « Acheteur ») compte
  comme une erreur.
- **Sorties structurées** : la syntaxe XMI n'est pas confiée au LLM, y compris pour les baselines. Leur taux
  de validité est donc plus haut que si elles écrivaient le `.ecore` elles-mêmes.
