# Inventaire LEGO pour Synology

Application web installée sur le NAS (paquet SPK) pour savoir quels sets LEGO possède chaque membre de la famille.

- Un profil par personne, avec son inventaire : quantité, état, note.
- Ajout par scan : lecteur USB ou Bluetooth, caméra du téléphone, photo du code, ou numéro du set.
- Catalogue de tous les sets avec « possédés » et « manquants », par thème et par personne.
- Export et import CSV, code d'accès facultatif.

## Installer

Il faut DSM 7.0 ou plus récent. Le paquet convient à tous les processeurs.

1. Dans DSM, ouvre **Centre de paquets**, puis **Installation manuelle**.
2. Choisis le fichier `inventaire-lego-…-noarch.spk`.
3. DSM signale un éditeur inconnu, car le paquet n'est pas signé par Synology. Accepte, puis termine l'installation.
4. Ouvre **Inventaire LEGO** depuis le menu principal de DSM, ou `http://ADRESSE-DU-NAS:8380`.
5. Crée les profils. Le catalogue se télécharge tout seul au premier démarrage.

Si le pare-feu de DSM est actif, autorise les ports 8380 et 8381 pour le réseau local.

Si le paquet refuse de démarrer parce que Python est introuvable, installe **Python 3.9** depuis le Centre de paquets, puis relance-le.

## Scanner

### Lecteur Inateck BCST-42 (ou tout lecteur en mode clavier)

Branche l'adaptateur USB sur l'ordinateur, ou associe le lecteur en Bluetooth au téléphone. Le lecteur se connecte à l'appareil où l'application est ouverte, pas au NAS.

Les réglages d'usine conviennent (clavier américain, « Entrée » après chaque code) : l'application lit les touches physiques, donc un ordinateur en AZERTY ne pose pas de problème.

Dans **Scanner**, choisis un nom pour que chaque bip ajoute le set directement chez cette personne. Avec « Choisir à chaque scan », la fiche du set s'ouvre et tu touches le nom.

### Caméra du téléphone

Les navigateurs n'ouvrent la caméra que sur une adresse sécurisée : `https://ADRESSE-DU-NAS:8381`. Le certificat est créé par le NAS lui-même, donc un avertissement s'affiche la première fois. Choisis « Avancé », puis continue.

Pour ne plus avoir d'avertissement, utilise un nom de domaine avec certificat Let's Encrypt et un proxy inversé DSM (**Panneau de configuration > Portail de connexion > Avancé**) vers `http://localhost:8380`.

Sans HTTPS, « Prendre le code en photo » fonctionne quand même.

### Codes inconnus

Le code-barres d'une boîte ne contient pas le numéro du set. L'application interroge deux bases publiques, qui ne connaissent pas toutes les boîtes. Quand un code est inconnu, tape le numéro imprimé sur la boîte : il est retenu pour la prochaine fois.

## Données

| Donnée | Source |
| --- | --- |
| Sets, thèmes, images | [Rebrickable](https://rebrickable.com/downloads/), base tenue par des passionnés, mise à jour chaque semaine |
| Codes-barres | [Open Products Facts](https://world.openproductsfacts.org/), puis [UPCitemdb](https://www.upcitemdb.com/) |

LEGO ne publie pas de base de données ouverte. Seuls les codes scannés sont envoyés aux bases de codes-barres. L'inventaire reste sur le NAS, dans `/var/packages/inventaire-lego/var/inventaire.db`.

Exporte l'inventaire en CSV (**Profils > Sauvegarde**) avant de désinstaller le paquet.

## Sécurité

Sans code d'accès, toute personne connectée au réseau local peut ouvrir et modifier l'inventaire. Définis un code dans **Profils** avant de rendre l'application accessible depuis Internet.

Code oublié, en SSH sur le NAS :

```sh
sudo python3 -c "import sqlite3; d=sqlite3.connect('/var/packages/inventaire-lego/var/inventaire.db'); d.execute(\"DELETE FROM settings WHERE key='access_code'\"); d.commit()"
```

## Développer

Le serveur n'utilise que la bibliothèque standard de Python 3.8. L'interface n'a pas d'étape de compilation.

```sh
python3 src/server.py --data /tmp/lego     # lancer en local
python3 -m unittest discover tests         # tester
python3 build.py                           # construire dist/*.spk
python3 tools/make_icons.py                # redessiner le logo
```

Pour publier une version, augmente `VERSION` dans `src/server.py`.

Bibliothèques incluses : [zxing-wasm](https://github.com/Sec-ant/zxing-wasm) (MIT) et la police Lexend (OFL), avec leurs licences dans `src/web/vendor`.

LEGO® est une marque du groupe LEGO, qui n'a aucun lien avec cette application.
