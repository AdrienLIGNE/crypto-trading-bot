# Bot de Day Trading Crypto (Déterministe + Passerelle Antigravity)

Bot de day trading crypto modulaire conçu pour fonctionner à **0 \$ de coût API** :
- **Exécution 100 % déterministe** en Python (indicateurs, signaux, gestion du risque, stop-loss / take-profit, breakeven, limite de perte journalière).
- **Données marché Binance publiques** (aucune clé API requise pour le backtesting ni le paper trading simulé).
- **Passerelle IA via Antigravity** :
  - Avant session : Antigravity met à jour `config/daily_setups.json` (biais `long_only` / `short_only` / `both` / `flat`, zones de prix, multiplicateur de risque, notes). Le bot en paper trading recharge ce fichier à chaud à chaque cycle.
  - Après session : le bot exporte ses trades (`logs/paper_trades.csv`, `logs/backtest_trades.csv`) et ses rapports Markdown (`logs/backtest_recap.md`, `logs/paper_recap.md`) pour analyse et amélioration avec Antigravity.

## Architecture

```text
config/
  bot_config.json       # Paramètres stratégie, capital, frais, slippage, gestion du risque
  daily_setups.json     # Setups du jour (éditable à chaud par Antigravity)
src/trading_bot/
  data_loader.py        # Téléchargement & cache OHLCV Binance
  indicators.py         # EMA, RSI, ATR, ADX, Volume SMA
  strategy.py           # Stratégie Trend + Pullback + Momentum (sans look-ahead)
  risk.py               # Sizing par % de risque, SL/TP ATR, breakeven, garde-fous journaliers
  backtester.py         # Backtest conservateur (frais, slippage, entrée à open[i+1], SL prioritaire)
  paper_trader.py       # Moteur paper trading temps réel avec persistance d'état
  recap.py              # Génération de rapports Markdown / JSON / CSV
  cli.py                # Commandes CLI
```

## Commandes rapides

Activer l'environnement virtuel :

```bash
source .venv/bin/activate
```

1. **Backtest sur 30 jours (BTC, ETH, SOL en 15m)** :
```bash
trading-bot backtest --days 30
```

2. **Tester un seul cycle de paper trading (vérification immédiate)** :
```bash
trading-bot paper --once
```

3. **Lancer le paper trading en continu** (vérification toutes les 30s) :
```bash
trading-bot paper --poll 30
```

4. **Générer le récapitulatif paper trading** :
```bash
trading-bot recap
```

5. **Lancer le dashboard web local (GUI)** :
```bash
trading-bot dashboard --port 8080
```
Puis ouvrir `http://127.0.0.1:8080` dans ton navigateur.

6. **Lancer les tests unitaires** :
```bash
pytest -v
```

## Déploiement Docker & k3s (Homelab)

### 1. Construire l'image Docker
```bash
docker build -t crypto-trading-bot:latest .
```

### 2. Importer l'image dans k3s (sans registry privé)
Si tu construis directement sur un nœud k3s :
```bash
docker save crypto-trading-bot:latest | sudo k3s ctr images import -
```
*(Ou pousse-la sur ton registry privé et mets à jour `image:` dans `k8s/deployment.yaml`.)*

### 3. Déployer le stack complet sur k3s
Adapte éventuellement `host:` dans `k8s/ingress.yaml`, puis :
```bash
kubectl apply -k k8s/
kubectl -n crypto-bot get pods,pvc,svc,ingress
```

### 4. Commandes utiles en production
* **Voir les logs en direct** :
  ```bash
  kubectl -n crypto-bot logs -f deploy/crypto-trading-bot
  ```
* **Accès rapide au dashboard sans Ingress (port-forward)** :
  ```bash
  kubectl -n crypto-bot port-forward svc/crypto-trading-bot 8080:80
  ```
* **Mettre à jour `daily_setups.json` à chaud** (rechargé automatiquement toutes les 30s) :
  ```bash
  kubectl -n crypto-bot cp config/daily_setups.json $(kubectl -n crypto-bot get pod -l app=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/config/daily_setups.json
  ```
* **Récupérer le journal des trades pour un recap Antigravity** :
  ```bash
  kubectl -n crypto-bot cp $(kubectl -n crypto-bot get pod -l app=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/logs/paper_trades.csv logs/paper_trades.csv
  ```

## Alertes Telegram (local & k3s)

1. Sur Telegram, parle à `@BotFather` → `/newbot` pour obtenir ton **`TELEGRAM_BOT_TOKEN`**.
2. Envoie un premier message (« /start ») à ton nouveau bot, puis récupère ton **`TELEGRAM_CHAT_ID`** (via `@userinfobot` ou en ouvrant `https://api.telegram.org/bot<TOKEN>/getUpdates`).
3. **En local** : copie `.env.example` en `.env`, remplis les deux lignes, puis teste avec :
   ```bash
   trading-bot notify-test
   ```
4. **Sur k3s** : copie `k8s/secret.example.yaml` en `k8s/secret.yaml`, remplis les deux lignes, puis :
   ```bash
   kubectl apply -f k8s/secret.yaml
   kubectl -n crypto-bot rollout restart deploy/crypto-trading-bot
   ```
   Tu peux aussi cliquer sur **« Test Telegram »** directement dans le dashboard !
