# Inventaire LEGO pour Synology

Application web installée sur le NAS (paquet SPK) pour savoir quels sets LEGO possède chaque membre de la famille.

- Un profil par personne, avec son inventaire : quantité, état, note.
- Ajout par scan : lecteur USB ou Bluetooth, caméra du téléphone, photo du code, ou numéro du set.
- Tous les sets LEGO classés par thème, avec ajout direct, « possédés » et « manquants ».
- MOC : photo, notice, pièces manquantes et liste d'achat BrickLink.
- Inventaire des pièces : celles des sets, et celles en vrac.
- Pièces de chaque set, avec photo, couleur et quantité, et notice PDF.
- Export et import CSV, code d'accès facultatif.

## Installer

Il faut DSM 7.0 ou plus récent. Le paquet convient à tous les processeurs.

1. Dans DSM, ouvre **Centre de paquets**, puis **Installation manuelle**.
2. Choisis le fichier `inventaire-lego-…-noarch.spk`.
3. DSM signale un éditeur inconnu, car le paquet n'est pas signé par Synology. Accepte, puis termine l'installation.
4. Ouvre **Inventaire LEGO** depuis le menu principal de DSM. Sur ton réseau, `http://ADRESSE-DU-NAS:8380` marche aussi, sans connexion.
5. Crée les profils. Le catalogue se télécharge tout seul au premier démarrage.

Si le pare-feu de DSM est actif, autorise les ports 8380 et 8381 pour le réseau local.

Si le paquet refuse de démarrer parce que Python est introuvable, installe **Python 3.9** depuis le Centre de paquets, puis relance-le.

## Mettre à jour

La roue dentée porte un point rouge quand une nouvelle version est publiée. Dans DSM, avec un compte administrateur, ouvre **Réglages > Mise à jour** et clique sur **Proposer dans le Centre de paquets**. L'application s'ajoute alors comme source de paquets (`http://127.0.0.1:8380/paquets`), et le Centre de paquets propose la mise à jour. L'inventaire est conservé.

Pour passer de la version 1.0 à la 1.1, installe le fichier `.spk` à la main, par-dessus l'ancienne version.

## À distance, par QuickConnect

Ouvre DSM avec ton adresse QuickConnect, connecte-toi, puis lance **Inventaire LEGO** depuis le menu principal. L'application s'affiche dans une fenêtre de DSM, à la même adresse que lui : QuickConnect la relaie donc comme le reste. Tout utilisateur connecté à DSM y a accès.

Cette adresse est sécurisée : la caméra du téléphone y fonctionne sans avertissement.

## Ajouter à la main

Dans **Mes sets LEGO**, clique sur **Ajouter un set**, tape le numéro (par exemple 75192), puis choisis à qui il est. Les noms du catalogue sont en anglais.

## Parcourir les sets par thème

**Sets LEGO** montre tous les thèmes, avec le nombre de sets et ceux que vous possédez. Ouvre un thème, puis touche **Ajouter** sous un set et choisis un nom. Si un nom est déjà choisi en haut de la page, le set va directement chez cette personne.

Dans un thème, tu peux chercher, choisir une année, trier, ou ne voir que les sets possédés ou manquants.

## Télécharger une notice

**Notice PDF**, sur la carte d'un set, télécharge la notice depuis le site LEGO. S'il y a plusieurs livrets, choisis lequel. LEGO n'a pas de PDF pour tous les sets, surtout les anciens. Le fichier passe par le NAS sans y être gardé.

## Voir les pièces d'un set

**Pièces**, sur la carte d'un set ou dans sa fiche, montre toutes ses pièces : photo, couleur, quantité et numéro. Les figurines sont en haut : touche-en une pour voir ses propres pièces. Les pièces de rechange sont à part, en bas, et ne comptent pas dans le total du set.

**Acheter sur BrickLink**, sous une pièce, cherche cette pièce dans cette couleur sur BrickLink, avec son numéro d'élément LEGO. Si BrickLink ne trouve rien, touche le numéro de la pièce, juste au-dessus : il montre la pièce dans toutes ses couleurs. BrickLink est une place de marché indépendante, le compte et la commande se font là-bas.

La recherche accepte un nom en anglais, un numéro de pièce ou une couleur. Certains sets n'ont pas de liste, surtout les produits dérivés.

Les listes se copient sur le NAS au premier démarrage, en une minute ou deux, puis chaque semaine. Elles occupent environ 30 Mo.

Dans une longue liste, une croix reste visible en haut à droite pour quitter la page. Dans un onglet principal, une flèche ramène en haut.

## Pièces

L'onglet **Pièces** a deux parties :

- **Issues des sets** additionne les pièces de tous les sets possédés, avec les figurines et selon le nombre d'exemplaires. Un set marqué incomplet n'est pas compté, les pièces de rechange non plus. Clique sur un numéro de set pour ouvrir sa fiche, ou sur « de plus » pour voir tous les sets qui contiennent la pièce.
- **En vrac** contient les pièces ajoutées à la main. Clique sur **Ajouter des pièces**, tape le numéro moulé sous la pièce ou un nom (« brique 2x4 »), choisis la couleur, puis la quantité par personne. Une liste « Rebrickable CSV » ou « BrickLink XML » peut aussi être importée.

## MOC

**Ajouter un MOC** demande l'adresse de sa page Rebrickable, ou juste un nom. Ajoute ensuite :

- la **liste de pièces** : sur la page Rebrickable du MOC, connecte-toi, ouvre l'inventaire, exporte-le en « Rebrickable CSV », puis importe le fichier. Rebrickable ne donne pas cette liste aux applications, d'où cette étape ;
- la **notice PDF** et une photo, si tu veux les garder sur le NAS. Un MOC payant s'achète chez son créateur.

L'application compare le MOC avec tes sets et tes pièces en vrac, pour tout le monde ou une seule personne. Le calcul suppose les sets démontés et complets.

### Acheter les pièces manquantes

BrickLink ne permet pas à une autre application de remplir un panier. **Acheter les pièces manquantes** prépare donc une liste : copie-la, ouvre BrickLink, colle-la dans « Upload BrickLink XML format », puis achète le tout depuis ta Wanted List. Les pièces dont le numéro BrickLink n'est pas sûr sont listées à part.

### Clé Rebrickable

Facultative et gratuite, elle s'ajoute dans **Réglages > Bases LEGO**. Elle permet de trouver les MOC faisables avec un seul de tes sets, et les numéros BrickLink des pièces imprimées. Elle reste sur le NAS.

## Scanner

### Lecteur Inateck BCST-42 (ou tout lecteur en mode clavier)

Branche l'adaptateur USB sur l'ordinateur, ou associe le lecteur en Bluetooth au téléphone. Le lecteur se connecte à l'appareil où l'application est ouverte, pas au NAS.

Pour l'essayer, ouvre **Réglages > Lecteur** : le code lu s'affiche sans rien ajouter. Tu peux aussi y désactiver le lecteur sur un appareil.

Les réglages d'usine conviennent (clavier américain, « Entrée » après chaque code) : l'application lit les touches physiques, donc un ordinateur en AZERTY ne pose pas de problème.

Dans **Scanner**, choisis un nom pour que chaque bip ajoute le set directement chez cette personne. Avec « Choisir à chaque scan », la fiche du set s'ouvre et tu touches le nom.

### Caméra du téléphone

Les navigateurs n'ouvrent la caméra que sur une adresse sécurisée : QuickConnect, ou `https://ADRESSE-DU-NAS:8381` sur ton réseau. Le certificat est créé par le NAS lui-même, donc un avertissement s'affiche la première fois. Choisis « Avancé », puis continue.

Sans HTTPS, « Prendre le code en photo » fonctionne quand même.

### Codes inconnus

Le code-barres d'une boîte ne contient pas le numéro du set. L'application cherche dans plusieurs bases, qui ne connaissent pas toutes les boîtes. Pour en reconnaître davantage, ajoute une clé Brickset gratuite dans **Réglages > Bases LEGO**. Quand un code est inconnu, tape le numéro imprimé sur la boîte : il est retenu pour la prochaine fois.

## Données

| Donnée | Source |
| --- | --- |
| Sets, thèmes, images | [Rebrickable](https://rebrickable.com/downloads/), base tenue par des passionnés, mise à jour chaque semaine |
| Pièces des sets | [Rebrickable](https://rebrickable.com/downloads/), copiées chaque semaine sur le NAS ; photos chargées à l'affichage |
| Notices | Site [LEGO](https://www.lego.com/fr-fr/service/building-instructions) |
| Codes-barres copiés sur le NAS | [Brickset](https://brickset.com/) avec ta clé, et [Open Products Facts](https://world.openproductsfacts.org/) |
| Codes-barres cherchés en ligne au moment du scan | Open Products Facts, puis [UPCitemdb](https://www.upcitemdb.com/) |

LEGO ne publie pas de base de données ouverte. Seuls les codes scannés sont envoyés aux bases de codes-barres. L'inventaire reste sur le NAS, dans `/var/packages/inventaire-lego/var/inventaire.db`. Les photos et notices des MOC sont dans le dossier `mocs`, à côté.

Exporte l'inventaire en CSV (**Réglages > Sauvegarde et accès**) avant de désinstaller le paquet. Ce fichier contient les sets. Les pièces en vrac s'exportent depuis leur page, et les MOC ne s'exportent pas.

## Sécurité

Dans DSM et par QuickConnect, il faut être connecté à DSM. Par l'adresse directe (ports 8380 et 8381), toute personne connectée au réseau local peut ouvrir et modifier l'inventaire, sauf si tu définis un code dans **Réglages > Sauvegarde et accès**. N'ouvre pas ces ports sur ta box.

Code oublié, en SSH sur le NAS :

```sh
sudo python3 -c "import sqlite3; d=sqlite3.connect('/var/packages/inventaire-lego/var/inventaire.db'); d.execute(\"DELETE FROM settings WHERE key='access_code'\"); d.commit()"
```

## Développer

Le serveur n'utilise que la bibliothèque standard de Python 3.8. L'interface n'a pas d'étape de compilation.

```sh
python3 src/server.py --data /tmp/lego     # lancer en local
python3 -m unittest discover tests         # tester
python3 build.py paquets "Ce qui change"   # construire et publier le paquet
python3 tools/make_icons.py                # redessiner le logo
```

`tests/fake_dsm.py` imite DSM pour essayer la fenêtre et `api.cgi` sans NAS.

Pour publier une version, augmente `VERSION` et `BUILD` dans `src/server.py`, lance `build.py` avec un texte, puis pousse le dossier `paquets` sur la branche `main`. Le dépôt doit rester public pour que les NAS lisent les mises à jour.

Bibliothèques incluses : [zxing-wasm](https://github.com/Sec-ant/zxing-wasm) (MIT) et la police Lexend (OFL), avec leurs licences dans `src/web/vendor`.

LEGO® est une marque du groupe LEGO, qui n'a aucun lien avec cette application.
