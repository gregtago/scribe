# Journal des versions — Scribe

Toutes les évolutions notables de Scribe sont consignées ici.
Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/).

## [1.2.0] — 2026-12-15

Version consacrée, de nouveau, à la consommation de ressources — et à la
lisibilité de ce que fait Scribe.

### Ajouté
- **Dossiers surveillés gérés depuis la fenêtre de Scribe.** Un onglet
  « Dossiers surveillés » permet d'**ajouter** et de **retirer** des dossiers.
  Scribe en surveille désormais **plusieurs**, et ne regarde que ceux-là. Le
  changement s'applique en quelques secondes, sans redémarrage du service ni
  droits d'administrateur. La liste reprend au départ le dossier choisi à
  l'installation. Un dossier introuvable (disque débranché) est signalé et
  laissé de côté sans bloquer les autres — auparavant le service refusait de
  démarrer. Retirer un dossier ne touche à aucun fichier.
- **Causes d'échec en clair, avec la conduite à tenir.** Un onglet « À voir »
  liste les fichiers que Scribe n'a pas pu traiter : cause lisible (PDF
  endommagé, fichier ouvert ailleurs, disque plein…), solution proposée,
  détail technique, et quatre boutons — Réessayer, Ouvrir l'emplacement, Ne
  plus signaler, Copier le détail. La liste survit au redémarrage du poste.
  Auparavant la fenêtre n'affichait que « erreur, voir le journal ».
- **Pause automatique** lorsque tous les fichiers échoueraient de la même
  façon (disque plein, moteur de reconnaissance absent), avec le motif affiché.
- `--diagnostic` affiche la liste des dossiers surveillés et les fichiers en
  échec.

### Corrigé
- **Les fichiers OneDrive « en ligne uniquement » étaient téléchargés.** Pour
  savoir si un PDF portait déjà du texte, Scribe l'ouvrait — ce qui force
  Windows à le faire redescendre du nuage. Sur une arborescence d'étude, cela
  revenait à rapatrier tout OneDrive sur le poste, puis à océriser des
  dossiers que personne n'avait ouverts. Ces fichiers sont désormais reconnus
  à leur attribut Windows, **sans être ouverts**, et ignorés ; leur nombre est
  affiché. Ils sont traités d'eux-mêmes le jour où ils deviennent locaux.
- **Un fichier en échec était retenté indéfiniment**, à chaque analyse
  complète : un PDF illisible relançait un OCR complet des dizaines de fois
  par jour. L'échec est maintenant mémorisé : plus d'essai tant que le fichier
  n'a pas changé (PDF endommagé, vide), ou essais de plus en plus espacés pour
  une cause passagère (2 min, 10 min, 1 h, puis toutes les 2 h).
- **Un PDF signé électroniquement était compté en erreur** et retenté sans
  fin. Il est désormais reconnu, laissé intact (l'OCR invaliderait sa
  signature) et considéré comme traité.
- **Un fichier vide (0 octet) bloquait le traitement pendant deux minutes** à
  chaque analyse, le temps d'attendre une stabilité qui ne viendrait pas.
- **Fichier temporaire abandonné** (`ocr_….pdf`) dans le dossier du client
  lorsque l'original était verrouillé au moment du remplacement final.

### Modifié
- **Scrutation des dossiers toutes les 60 s** au lieu de 15, et **analyse
  complète toutes les 2 h** au lieu de 30 min. Ces valeurs sont aussi des
  **planchers**, appliqués aux installations existantes dont le `config.toml`
  porte les anciennes valeurs en toutes lettres. Contrepartie : un PDF
  fraîchement numérisé est pris en charge en une minute environ.
- Le parcours des dossiers obtient les attributs de chaque fichier en même
  temps que son nom, sans accès disque supplémentaire.
- **L'installeur ne demande plus le dossier à surveiller.** La question
  n'avait plus lieu d'être, la liste se gérant dans la fenêtre — et lors d'une
  mise à jour la réponse était ignorée. À la première installation, la
  fenêtre de Scribe s'ouvre sur l'onglet « Dossiers surveillés » ; Scribe ne
  surveille rien tant qu'un dossier n'y a pas été ajouté. `watch_dir` devient
  facultatif dans `config.toml`.
- De nouveaux tests de non-régression (`tests/test_surveillance.py`) figent
  ces comportements et tournent à chaque compilation.

[1.2.0]: https://github.com/gregtago/scribe/releases/tag/v1.2.0

## [1.1.0] — 2026-09-10

Version consacrée à la consommation de ressources. Scribe faisait travailler
le poste beaucoup plus que nécessaire, y compris lorsqu'il n'avait rien à
faire.

### Corrigé
- **Boucle de retraitement.** Le registre des fichiers déjà traités ne
  reposait que sur la taille et la date de modification. Or la synchronisation
  OneDrive, les sauvegardes et les antivirus retouchent la date sans toucher
  au contenu : Scribe croyait le fichier modifié, le réocérisait, ce qui
  changeait réellement sa date, et le même PDF repartait indéfiniment au
  traitement. Le registre compare désormais aussi l'**empreinte du contenu**,
  et répare son entrée au lieu de relancer l'OCR. C'est ce qui expliquait que
  le nombre de fichiers à traiter augmente sans qu'aucun document n'arrive.
- **Compteurs faussés.** Un fichier seulement contrôlé était compté comme un
  fichier traité. Les PDF réellement océrisés, ceux déjà à jour et ceux en
  erreur sont maintenant distingués.
- **Ré-analyse d'un PDF que Scribe vient lui-même de réécrire** : l'écriture
  du résultat déclenchait un nouveau tour de file pour rien.
- **Les messages d'OCRmyPDF fuyaient sur la sortie d'erreur, sans plafond.**
  OCRmyPDF capture la sortie de Ghostscript et de Tesseract puis la réémet par
  son propre logger Python. Comme seul le logger `scribe` était configuré, ce
  logger-là n'avait aucun destinataire : Python basculait sur son handler de
  dernier recours, qui écrit sur `stderr` — que le service redirige vers
  `service-err.log`, un fichier sans aucune limite de taille. Un journal de
  67 Mo a été constaté ainsi, alors que ces avertissements n'apparaissaient
  **jamais** dans `scribe.log`. Les handlers sont désormais posés sur le logger
  racine : tout atterrit dans le journal plafonné et rotatif.
- **Journaux du service sans aucune limite de taille.** L'installeur applique
  désormais à `service-out.log` et `service-err.log` une rotation à 2 Mo, à
  chaud — filet de sécurité pour ce qui échapperait encore à la journalisation
  Python.
- **La sortie console écrivait sur `stderr`.** `logging.StreamHandler()` sans
  argument vise la sortie d'erreur, alors que la condition testait la sortie
  standard. Sans effet sur le service (fenêtré), mais les lignes seraient
  reparties dans `service-err.log` sur un exécutable à console. La cible est
  maintenant explicite.
- **Rotation de `scribe.log` défaillante en silence.** Elle procède par
  renommage, et sous Windows un renommage échoue si un autre programme tient le
  fichier ouvert (antivirus, visionneuse) ; `logging` avalait l'erreur et le
  journal grossissait sans fin. Au démarrage, un journal hors gabarit est
  maintenant mis de côté — **renommé, jamais supprimé**.

### Ajouté
- Réglage **`jobs`** : nombre de cœurs accordés à l'OCR. Par défaut la moitié
  des cœurs — auparavant OCRmyPDF les prenait **tous**, et le poste se figeait
  pendant le traitement d'un gros PDF.
- Réglage **`priority`** (`basse` par défaut, `inactive`, `normale`) : abaisse
  la priorité processeur et les entrées/sorties du service. Tesseract et
  Ghostscript en héritent.
- Réglage **`poll_interval`** : intervalle de scrutation du dossier.
- Commandes **`--diagnostic`** (réglages appliqués, état du registre et volume
  des journaux) et **`--purger-registre`**.
- Commande **`--analyser-journal`** : dépouille les journaux, archives
  comprises, et indique combien de fois chaque PDF a été traité — ce qui permet
  de constater une boucle de retraitement plutôt que de la supposer — ainsi que
  les **lignes les plus répétées**, chiffres masqués pour regrouper les
  variantes. Ce second relevé est la seule lecture utile de `service-err.log`,
  qui ne contient aucun « Traitement : ».

### Modifié
- **Contrôle préalable avant OCR** : si toutes les pages portent déjà du texte,
  Scribe s'arrête en quelques millisecondes au lieu de lancer Tesseract et
  Ghostscript, et surtout ne réécrit pas le fichier — donc ne relance pas la
  synchronisation OneDrive.
- **Scrutation du dossier toutes les 15 s** au lieu d'une fois par seconde
  (valeur par défaut de watchdog, jamais explicitée). Chaque tour relisant
  toute l'arborescence, c'était la cause principale du disque qui travaillait
  en permanence.
- **Analyse complète toutes les 30 min** au lieu de 5, et seulement quand la
  file d'attente est vide.
- Le registre est écrit en **format compact**, de façon **groupée**, et ses
  entrées obsolètes sont **purgées** au démarrage : il était réécrit en entier
  à chaque fichier et grossissait sans fin.
- L'app de la barre des tâches ne redessine plus sa fenêtre chaque seconde
  quand celle-ci est masquée ou que rien n'a changé.
- Des **tests de non-régression** (`tests/test_ressources.py`) figent ces
  garde-fous et tournent à chaque compilation. Ils simulent le moteur OCR et
  ne demandent donc ni Tesseract ni Ghostscript.

[1.1.0]: https://github.com/gregtago/scribe/releases/tag/v1.1.0

## [1.0.0] — 2026-07-11

Première version publiée. Scribe est un logiciel Windows qui océrise
automatiquement, en tâche de fond, les PDF scannés d'un dossier.

### Fonctionnalités
- **Service Windows** (`Scribe`) qui surveille un dossier et tous ses
  sous-dossiers et transforme les PDF « image » en PDF **texte recherchable**
  (moteur OCRmyPDF / Tesseract). L'original est **remplacé** sur place.
- **Installeur `.exe` autonome** : Tesseract (français) et Ghostscript sont
  embarqués, aucun prérequis à installer. L'assistant demande le dossier à
  surveiller et installe/démarre le service.
- **Icône dans la barre des tâches** avec **fenêtre de progression** : nombre
  de PDF traités / restants, fichier en cours, barre d'avancement et liste des
  derniers fichiers traités.
- **Priorité aux nouveaux fichiers** : un PDF déposé passe devant le lot de
  fichiers déjà présents au démarrage.
- Traitement **idempotent** (jamais de double OCR), remplacement **atomique**,
  redressement et rotation automatiques des pages, **journal** détaillé.
- Compilation automatisée et **auto-testée** sur Windows (GitHub Actions).

### Notes
- L'installeur n'est pas signé numériquement : Windows affiche un avertissement
  SmartScreen à la première exécution (voir le README, section « Installeur non
  signé »).

[1.0.0]: https://github.com/gregtago/pdfpdf/releases/tag/v1.0.0
