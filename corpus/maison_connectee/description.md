Une maison connectée a une adresse et comporte des pièces. Une pièce a un nom et une surface, et contient
des appareils. Tout appareil a un identifiant, un modèle, un niveau de batterie facultatif en pourcentage
et indique s'il est en ligne.

Un appareil est soit un capteur, soit un actionneur. Un capteur mesure une grandeur (température, humidité,
mouvement ou luminosité) avec une unité et conserve un historique de mesures ; une mesure a une valeur et un
horodatage. Un actionneur a un type (lampe, volet, chauffage ou alarme) et un état allumé ou éteint.

L'habitant définit des règles d'automatisation. Une règle a un nom, peut être activée ou désactivée, et
comprend au moins une condition et au moins une action. Une condition compare la dernière mesure d'un capteur
à un seuil au moyen d'un opérateur (inférieur, supérieur ou égal). Une action envoie une commande textuelle à
un actionneur, après un délai en secondes.

Le niveau de batterie est compris entre 0 et 100. Le délai d'une action n'est pas négatif. Deux appareils
n'ont jamais le même identifiant.
