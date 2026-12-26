Une boutique en ligne a un nom et propose des produits classés en catégories. Une catégorie a un libellé
et peut contenir des sous-catégories. Un produit a une référence, une désignation, un prix unitaire et une
quantité en stock ; il appartient à une seule catégorie.

Un client a un nom, un courriel et une ou plusieurs adresses. Une adresse comprend une rue, un code postal,
une ville et un pays. Un client passe des commandes. Une commande a un numéro, une date et un statut : en
attente, payée, expédiée, livrée ou annulée. Elle est livrée à une adresse et se compose d'au moins une ligne
de commande. Chaque ligne porte sur un produit et précise la quantité et le prix appliqué.

Une commande peut être réglée par un paiement, qui a une date et un montant. Un paiement se fait soit par
carte, avec les quatre derniers chiffres et la date d'expiration, soit par virement, avec un IBAN.

La quantité d'une ligne est strictement positive. Une commande payée, expédiée ou livrée a un paiement dont
le montant est égal au total des lignes. L'adresse de livraison est une des adresses du client.
