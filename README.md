# Scribe — reconnaissance de texte sur PDF, en tâche de fond

**Scribe** tourne **en tâche de fond sous Windows**. Il surveille un ou
plusieurs dossiers (et **tous leurs sous-dossiers**) et, dès qu'un PDF
« image » (un scan) y apparaît, il lance automatiquement une **reconnaissance de texte (OCR)** et
remplace le fichier par une version **PDF texte recherchable** — même
apparence, mais on peut désormais faire `Ctrl+F`, copier le texte et
l'indexer.

Le moteur utilisé est [OCRmyPDF](https://ocrmypdf.readthedocs.io/) (basé sur
Tesseract), la référence libre pour ce besoin.

> **Deux façons de l'utiliser :**
>
> - **Installeur autonome (recommandé)** — un `.exe` qui installe un vrai
>   **service Windows** et embarque tout le nécessaire (Tesseract, Ghostscript).
>   Rien d'autre à installer sur le poste. Voir
>   [build/README-build.md](build/README-build.md).
> - **Manuellement en Python** — pour tester ou personnaliser, voir les
>   sections ci-dessous.

---

## Version installeur (service Windows autonome)

Pour la plupart des usages, préférez l'**installeur** : il crée un service
Windows `Scribe` qui démarre automatiquement avec le PC, se relance en
cas d'incident, et n'exige aucun prérequis (Tesseract et Ghostscript sont
embarqués).

- Comment obtenir/compiler l'installeur : **[build/README-build.md](build/README-build.md)**
- Versions publiées (téléchargement permanent) : onglet **Releases** du dépôt.
  La compilation est automatisée sur Windows via GitHub Actions.

Les sections ci-dessous décrivent l'usage **manuel en Python** (développement,
tests, ou installation sans passer par l'installeur).

### Installeur non signé (avertissement Windows SmartScreen)

L'installeur n'est **pas signé numériquement** : à la première exécution,
Windows affiche « **Windows a protégé votre ordinateur** » (SmartScreen) ou un
avertissement d'éditeur inconnu. Ce n'est pas un virus, c'est le comportement
normal pour tout logiciel sans certificat payant.

Pour l'installer malgré tout : cliquez sur **« Informations complémentaires »**
puis sur **« Exécuter quand même »**. Une seule fois par version.

Pour **supprimer complètement** cet avertissement, il faut signer l'exécutable
avec un **certificat de signature de code** (payant, ~200–500 €/an, délivré par
une autorité comme DigiCert, Sectigo, Certum…). Une fois le certificat obtenu,
la signature peut être ajoutée automatiquement à la compilation (signtool dans
GitHub Actions). Voir [build/README-build.md](build/README-build.md).

### Choisir les dossiers surveillés

L'installeur ne demande aucun dossier : à la première installation, la fenêtre
de Scribe s'ouvre d'elle-même sur cet onglet, et Scribe ne surveille rien tant
qu'un dossier n'y a pas été ajouté.

Double-cliquez sur l'icône de Scribe, en bas à droite de l'écran, puis ouvrez
l'onglet **« Dossiers surveillés »**. **Ajouter…** et **Retirer** modifient la
liste ; le changement est pris en compte en quelques secondes, sans
redémarrage et sans droits d'administrateur.

- Scribe ne regarde **que** les dossiers de cette liste, sous-dossiers
  compris. Moins il y en a, moins il sollicite le poste : préférez les
  dossiers où arrivent réellement des scans à une arborescence entière.
- **Retirer** un dossier ne supprime ni ne modifie aucun fichier : Scribe
  cesse seulement de le regarder.
- Un dossier **introuvable** (disque débranché, lecteur réseau hors ligne) est
  signalé en rouge et laissé de côté ; il est repris dès qu'il réapparaît.
- Un dossier déjà couvert par un autre de la liste est refusé, pour ne pas
  parcourir deux fois les mêmes fichiers.

### Fichiers OneDrive « en ligne uniquement »

Un fichier OneDrive marqué d'un nuage n'est pas réellement sur le poste : il
serait téléchargé dès qu'un programme l'ouvre. **Scribe ne les ouvre jamais** :
il les reconnaît à leur attribut Windows et les ignore. L'onglet
« Progression » indique combien de PDF sont dans ce cas.

Un tel fichier est traité de lui-même le jour où il devient local — parce que
vous l'avez ouvert, ou marqué « Toujours conserver sur cet appareil ». Les
numérisations, qui arrivent en local, sont traitées normalement.

### Quand un fichier n'a pas pu être traité

L'onglet **« À voir »** liste les fichiers en échec avec, pour chacun, la
**cause en clair** et **ce qu'il convient de faire** :

| Cause | Est-ce un problème ? | Suite |
|-------|----------------------|-------|
| PDF signé électroniquement | Non | Laissé intact (l'OCR invaliderait la signature). N'apparaît pas dans « À voir ». |
| PDF protégé par un mot de passe | Non | Laissé intact. N'apparaît pas dans « À voir ». |
| Fichier ouvert ailleurs, ou accès refusé | Passager | Nouvel essai automatique ; fermez le document. |
| Fichier en cours de copie ou de synchronisation | Passager | Nouvel essai automatique. |
| Fichier OneDrive indisponible | Passager | Nouvel essai automatique ; vérifiez OneDrive. |
| PDF endommagé ou illisible | Oui | Plus d'essai tant que le fichier n'a pas changé ; à renumériser. |
| Fichier vide (0 octet) | Oui | Idem ; à renumériser ou recopier. |
| Disque plein | Oui | Scribe se met **en pause** ; libérez de l'espace puis « Reprendre ». |
| Moteur de reconnaissance introuvable | Oui | Scribe se met **en pause** ; réinstallez Scribe. |
| Autre échec | À voir | Détail technique affiché ; « Réessayer », puis le transmettre s'il persiste. |

Les essais automatiques s'espacent : 2 minutes, 10 minutes, 1 heure, puis
toutes les 2 heures. Trois boutons agissent sur le fichier sélectionné :
**Réessayer** (tout de suite), **Ouvrir l'emplacement**, et **Ne plus
signaler** (Scribe l'oublie, sauf si le fichier est modifié). **Copier le
détail** place la cause et le message technique dans le presse-papiers.

### Où trouver le journal (log)

Le journal détaillé de tout ce que fait Scribe se trouve dans un dossier
**caché** de Windows :

```
C:\ProgramData\Scribe\scribe.log
```

`ProgramData` est masqué par défaut. Le plus simple : collez ce chemin dans la
barre d'adresse de l'Explorateur, ou utilisez le raccourci **« Journal de
Scribe »** créé dans le menu Démarrer, ou le bouton **« Ouvrir le journal »**
de la fenêtre de progression.

---

## 1. Ce qu'il fait, concrètement

- Surveille en continu le dossier de votre choix, sous-dossiers compris.
- Détecte les nouveaux PDF **et** re-scanne périodiquement (filet de sécurité,
  utile sur les lecteurs réseau).
- N'océrise que les pages « image » : un PDF déjà textuel est laissé
  intact (traitement **idempotent**, jamais de double OCR).
- **Remplace purement et simplement l'original** par la version recherchable
  (aucune sauvegarde par défaut ; une copie reste activable si besoin).
- Corrige l'inclinaison et l'orientation des pages scannées de travers.
- Traite les fichiers **un par un** pour ne pas saturer le poste.
- **Priorité aux nouveaux fichiers** : un PDF déposé maintenant passe devant le
  lot de fichiers déjà présents au démarrage (plus d'attente derrière la file).
- **Icône dans la barre des tâches** (bas à droite) avec une **fenêtre de
  progression** : nombre de PDF traités / restants, fichier en cours, barre
  d'avancement, derniers fichiers traités. Voir la section dédiée ci-dessous.
- **Pause / reprise** du traitement depuis l'icône ou la fenêtre (bouton
  « Mettre en pause »). Utile pour libérer le PC ponctuellement. Le service
  reste en place ; pour l'arrêter complètement, arrêtez le service `Scribe`
  (services.msc ou `Stop-Service Scribe`).
- Tient un **journal** (`scribe.log`) de tout ce qu'il fait.

> **Comment ça marche.** Le travail d'OCR est fait par un *service Windows*
> (robuste, en fond). Comme un service ne peut pas afficher d'interface, une
> petite **application compagnon** (`scribe-tray.exe`) démarre à l'ouverture de
> session et affiche l'icône + la progression, en lisant l'état publié par le
> service. Double-cliquez l'icône pour ouvrir la fenêtre de progression.

---

## 2. Prérequis à installer (une seule fois)

Le moteur OCR a besoin de trois briques. Sous Windows :

1. **Python 3.11 ou plus** — <https://www.python.org/downloads/>
   Cochez « *Add Python to PATH* » pendant l'installation.
2. **Tesseract OCR** (avec la langue française) —
   <https://github.com/UB-Mannheim/tesseract/wiki>
   Pendant l'installation, dans « *Additional language data* », cochez
   **French**. Notez le dossier d'installation (souvent
   `C:\Program Files\Tesseract-OCR`).
3. **Ghostscript** — <https://ghostscript.com/releases/gsdnld.html>

> Astuce : la façon la plus simple d'installer les trois est
> [Chocolatey](https://chocolatey.org/), dans un PowerShell **administrateur** :
>
> ```powershell
> choco install python tesseract ghostscript -y
> choco install tesseract-lang -y   # packs de langues, dont le français
> ```

Vérifiez que Tesseract et Ghostscript sont bien dans le `PATH` (ouvrez une
**nouvelle** invite de commandes) :

```powershell
tesseract --version
gswin64c --version
```

---

## 3. Installation du service

Dans une invite de commandes, placez-vous dans le dossier `scribe` puis :

```powershell
python -m pip install -r requirements.txt
```

Copiez le modèle de configuration et adaptez-le :

```powershell
copy config.example.toml config.toml
notepad config.toml
```

L'essentiel à régler dans `config.toml` :

```toml
watch_dir = "C:/Users/VOTRE_NOM/Documents/PDF"   # le dossier à surveiller
languages = ["fra"]                              # "fra", ou ["fra","eng"]
keep_backup = false                              # remplacement pur (sans sauvegarde)
```

> Écrivez les chemins avec des barres obliques normales `/` — c'est accepté
> sous Windows et évite les soucis d'échappement.

---

## 4. Tester avant de le mettre en tâche de fond

Lancez-le dans une fenêtre pour voir ce qu'il fait :

```powershell
python -m scribe
```

Déposez un PDF scanné dans le dossier surveillé : il doit être traité en
quelques secondes (le journal s'affiche à l'écran). `Ctrl+C` pour arrêter.

Pour traiter uniquement les fichiers déjà présents puis quitter :

```powershell
python -m scribe --once
```

---

## 5. Le faire démarrer tout seul (tâche de fond)

Une tâche planifiée le lance **sans fenêtre** à chaque ouverture de session :

```powershell
powershell -ExecutionPolicy Bypass -File install\install-task.ps1
```

Puis, pour le démarrer immédiatement sans redémarrer la session :

```powershell
Start-ScheduledTask -TaskName "Scribe"
```

Pour le désinstaller :

```powershell
powershell -ExecutionPolicy Bypass -File install\uninstall-task.ps1
```

---

## 6. Réglages disponibles (`config.toml`)

| Clé              | Rôle                                                            |
|------------------|-----------------------------------------------------------------|
| `watch_dir`      | Facultatif. Dossier surveillé au départ ; remplacé par la liste de la fenêtre Scribe dès qu'elle est modifiée. |
| `languages`      | Langues Tesseract, ex. `["fra"]` ou `["fra","eng"]`.            |
| `keep_backup`    | `false` (défaut) = remplacement pur. `true` = garder une copie. |
| `backup_dir`     | Si `keep_backup=true` : sous-dossier ; vide → `<nom>.orig.pdf`. |
| `optimize`       | Compression `0`–`3` (`1` = sûr). Coûteux en processeur.        |
| `deskew`         | Redresse les pages scannées de travers. Coûteux.               |
| `rotate_pages`   | Remet les pages dans le bon sens. Coûteux (passe en plus).     |
| `skip_if_text`   | `true` = ne pas retraiter un PDF portant déjà du texte.         |
| `jobs`           | Cœurs accordés à l'OCR. `0` = moitié des cœurs (défaut).       |
| `priority`       | `basse` (défaut), `inactive` ou `normale`.                     |
| `use_polling`    | `true` = scrutation régulière, plus fiable sur lecteur réseau. |
| `poll_interval`  | Intervalle de scrutation, en secondes (défaut et minimum `60`). |
| `stable_seconds` | Délai de stabilité avant traitement (copie terminée).          |
| `rescan_seconds` | Ré-analyse complète périodique (défaut et minimum `7200`, soit 2 h ; `0` pour désactiver). |
| `log_file`       | Fichier journal.                                               |

### Si Scribe consomme trop de ressources

Scribe est conçu pour s'effacer derrière votre travail, mais l'arbitrage entre
rapidité de l'OCR et confort du poste vous appartient. Quatre leviers, du plus
efficace au plus fin :

0. **La liste des dossiers surveillés** — c'est de loin le premier levier :
   chaque dossier listé est reparcouru en entier à chaque scrutation. Ne
   gardez que ceux où arrivent des scans (voir « Choisir les dossiers
   surveillés »).
1. **`jobs` et `priority`** — le poste se fige pendant l'OCR d'un gros PDF ?
   `jobs = 1` et `priority = "inactive"` rendent Scribe quasi invisible ;
   l'OCR est plus long, mais il travaille en tâche de fond.
2. **`poll_interval` et `rescan_seconds`** — le disque travaille en
   permanence, ou OneDrive se synchronise sans arrêt, alors qu'il n'y a aucun
   nouveau PDF ? Chaque tour de scrutation relit **toute** l'arborescence
   surveillée. Les valeurs par défaut (une scrutation par minute, une analyse
   complète toutes les 2 heures) sont aussi des minimums ; vous pouvez les
   espacer davantage, par exemple `poll_interval = 300`.
3. **`deskew`, `rotate_pages` et `optimize`** — ces trois options font l'essentiel
   du travail processeur. Les passer à `false` / `0` accélère très nettement le
   traitement, au prix de pages parfois de travers et de fichiers un peu plus lourds.

Pour savoir où vous en êtes, la commande de diagnostic affiche les réglages
réellement appliqués et l'état du registre des fichiers traités :

```
scribe.exe --diagnostic
```

(en Python : `python -m scribe --diagnostic`). Si elle signale des entrées
obsolètes, `--purger-registre` les retire.

### Si le journal est devenu énorme

`C:\ProgramData\Scribe\` contient plusieurs journaux, et ils n'ont pas la même
origine :

- **`scribe.log`** est écrit par Scribe et **tourne** : 2 Mo par fichier,
  5 archives, soit 12 Mo au maximum. S'il dépasse largement ce gabarit, c'est
  que la rotation a échoué — sous Windows, elle procède par renommage, et un
  antivirus ou une visionneuse qui tient le fichier ouvert la fait échouer en
  silence. Scribe met désormais un tel journal de côté à son démarrage : il est
  **renommé** en `scribe-AAAAMMJJ-HHMMSS.log.ancien`, jamais supprimé.
- **`service-err.log`** est le plus gros piège, et la cause constatée d'un
  journal de 67 Mo. OCRmyPDF **capture** la sortie de Ghostscript et de
  Tesseract, puis la réémet par son propre logger Python. Ce logger n'ayant
  aucun destinataire configuré, Python basculait sur son « handler de dernier
  recours », qui écrit sur la sortie d'erreur — que le service redirige vers
  `service-err.log`, sans aucune limite de taille. Les avertissements de
  Ghostscript, très nombreux sur des scans, y étaient donc recopiés
  indéfiniment **sans jamais apparaître dans `scribe.log`**, là où vous les
  auriez vus. Ces messages atterrissent désormais dans `scribe.log`, plafonné,
  et l'installeur applique en plus une rotation à 2 Mo aux fichiers du service.

Pour savoir ce que contiennent ces méga-octets :

```
scribe.exe --analyser-journal
```

La commande dépouille tous les journaux, archives comprises, et indique deux
choses :

- **combien de fois chaque PDF a été traité** — un même acte qui revient des
  dizaines de fois est la signature d'une boucle de retraitement ;
- **les lignes les plus répétées**, chiffres masqués pour regrouper les
  variantes. C'est la seule lecture utile de `service-err.log`, où l'on ne
  trouve pas de « Traitement : » mais le même avertissement recopié des
  centaines de milliers de fois :

```
  Lignes les plus répétées (chiffres masqués par « # ») :
     412330 fois (49.6 %)  **** Error: Ignoring zero-size a page, page #.
     412330 fois (49.6 %)  Estimating resolution as #
```

Les garde-fous correspondants sont couverts par des tests, exécutés à chaque
compilation et lançables à la main — ils ne demandent ni Tesseract ni
Ghostscript :

```
python tests/test_ressources.py
```

---

## 7. En cas de souci

- **« Dépendance manquante »** dans le journal → Tesseract ou Ghostscript
  n'est pas installé, ou pas dans le `PATH`. Rouvrez une invite après
  l'installation.
- **Rien ne se passe sur un lecteur réseau** → laissez `use_polling = true`.
- **PDF ignoré** → il est peut-être déjà textuel, signé électroniquement ou
  protégé par mot de passe (rien à faire, indiqué dans le journal), ou encore
  « en ligne uniquement » dans OneDrive (traité dès qu'il sera téléchargé).
- **Un fichier n'est pas traité** → ouvrez l'onglet « À voir » de la fenêtre :
  la cause et la conduite à tenir y sont indiquées.
- **Le nombre de fichiers à traiter augmente alors que rien de nouveau
  n'arrive** → c'était le symptôme d'une boucle de retraitement, corrigée :
  la synchronisation OneDrive retouchait la date des fichiers, que Scribe
  prenait pour une modification. Le registre compare désormais aussi
  l'empreinte du contenu. Lancez `--diagnostic` pour vérifier.
- **Le poste rame** → voir « Si Scribe consomme trop de ressources » au §6.
- Consultez `scribe.log` : chaque fichier traité, ignoré ou en erreur y
  est tracé.

---

## 8. Structure du projet

```
scribe/
├── scribe/
│   ├── __main__.py       # point d'entrée du service : python -m scribe
│   ├── config.py         # lecture de config.toml
│   ├── paths.py          # chemins + localisation des moteurs embarqués
│   ├── watcher.py        # surveillance + file d'attente (prioritaire)
│   ├── folders.py        # liste des dossiers surveillés (dossiers.json)
│   ├── cloud.py          # fichiers OneDrive « en ligne uniquement »
│   ├── causes.py         # causes d'échec en clair + conduite à tenir
│   ├── problems.py       # registre des fichiers en échec (erreurs.json)
│   ├── processor.py      # OCR d'un PDF (OCRmyPDF)
│   ├── state.py          # suivi des fichiers déjà traités
│   ├── resources.py      # bridage CPU : priorité du processus, parallélisme
│   ├── journal.py        # dépouillement des journaux (--analyser-journal)
│   ├── status.py         # publication de l'avancement (status.json)
│   ├── tray.py           # app barre des tâches : icône + progression
│   └── logging_setup.py  # journalisation
├── tests/                # tests de non-régression (moteur OCR simulé)
│   ├── test_ressources.py
│   └── test_surveillance.py
├── build/                # fabrication de l'installeur
│   ├── entrypoint.py     # point d'entrée PyInstaller (service)
│   ├── tray-entrypoint.py# point d'entrée PyInstaller (barre des tâches)
│   ├── scribe.spec       # spec PyInstaller du service
│   ├── scribe-tray.spec  # spec PyInstaller de l'app barre des tâches
│   ├── fetch-vendor.ps1  # récupère Tesseract/Ghostscript/NSSM
│   ├── installer.iss     # script Inno Setup (.exe)
│   └── README-build.md   # guide de compilation
├── install/              # route manuelle (tâche planifiée)
│   ├── install-task.ps1
│   ├── uninstall-task.ps1
│   └── run.bat
├── config.example.toml
├── requirements.txt
├── pyproject.toml
└── README.md
```
