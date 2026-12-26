# Agents LLM pour la génération de métamodèles de domaine


## Contexte

La modélisation de domaine est une étape clé de l'IDM, mais elle est coûteuse en expertise. Les LLM savent produire des modèles, mais leurs sorties sont souvent incohérentes ou non conformes. Ce projet étudie si une approche multi-agents avec validation formelle améliore la qualité des métamodèles générés.

## Objectif

Concevoir un système multi-agents qui, à partir de la description textuelle d'un domaine, produit :

- un métamodèle Ecore valide ;
- des contraintes OCL ;
- un modèle instance conforme ;
- la justification des choix de modélisation.

## Architecture (à titre indicative. Vous pouvez l'adapter ou la changer)

Le système comprend quatre agents :

- un **Analyste**, qui extrait les concepts du texte ;
- un **Concepteur**, qui produit le métamodèle ;
- un **Validateur**, qui s'appuie sur EMF et OCL et dont les erreurs renvoient au Concepteur pour correction ;
- un **Critique**, qui repère les défauts de modélisation et propose des refactorings.

Au moins une vérification doit être outillée, et non uniquement confiée à un LLM.

## Évaluation

- **Corpus** : au moins 6 domaines techniques ou métiers.
- **Métriques** :
  - taux de validité ;
  - précision, rappel et F1 sur les classes, les attributs et les références ;
  - évaluation humaine notée sur une échelle de Likert par exemple ;
  - coût en tokens et en temps.
- **Comparaisons** :
  - le système complet face à un LLM seul (zero-shot et few-shot).

## Stack suggérée

LangGraph ou LangChain4j, EMF, PyEcore, OCL, ....

