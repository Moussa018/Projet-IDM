Un projet logiciel a un nom et l'URL de son dépôt. Il définit des pipelines d'intégration continue. Un
pipeline a un nom, une branche cible et un déclencheur : push, planifié ou manuel. Il est formé d'une suite
ordonnée d'au moins une étape.

Une étape a un nom et contient au moins un job. Un job a un nom, une image de conteneur, un délai maximal en
minutes et indique si son échec est toléré. Il exécute une liste ordonnée d'une ou plusieurs commandes, qui
sont de simples lignes de texte. Un job peut dépendre d'autres jobs. Il peut utiliser des variables, qui ont
une clé, une valeur et peuvent être secrètes, et produire des artefacts, qui ont un nom, un chemin et une
durée de conservation en jours.

Chaque exécution d'un pipeline est conservée avec son numéro, sa date de début, sa date de fin éventuelle et
son statut : en cours, réussie, échouée ou annulée.

Un job ne dépend jamais de lui-même, directement ou indirectement. Le délai maximal est strictement positif.
Une exécution qui n'est plus en cours a une date de fin. Les noms des jobs d'une étape sont uniques.
