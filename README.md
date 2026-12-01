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

Le déploiement sur le cluster K3s homelab utilise :
- Image publiée sur GHCR : `ghcr.io/adrienligne/crypto-trading-bot` (via `.github/workflows/ci.yml` et `release.yml`).
- Namespace dédié : `crypto-prod`.
- Routage **Traefik IngressRoute** (`crypto.home.lab` et `crypto.adrienperso.com`) protégé par **Authelia ForwardAuth** et TLS Let's Encrypt.
- Secrets synchronisés depuis **OpenBao** (`secret/data/crypto-trading-bot/production`) via **External Secrets Operator**.

Voir [k8s/README.md](k8s/README.md) pour la procédure complète et les prérequis homelab.

### Déploiement manuel rapide
```bash
export KUBECONFIG="/Users/adrien/WebstormProjects/homelab/kubeconfig"
kubectl apply -k k8s/
kubectl -n crypto-prod get pods,pvc,externalsecret,ingressroute
```

### Commandes utiles en production
* **Voir les logs en direct** :
  ```bash
  kubectl -n crypto-prod logs -f deploy/crypto-trading-bot
  ```
* **Accès rapide au dashboard sans Ingress (port-forward)** :
  ```bash
  kubectl -n crypto-prod port-forward svc/crypto-trading-bot 8080:80
  ```
* **Mettre à jour `daily_setups.json` à chaud** (rechargé automatiquement toutes les 30s) :
  ```bash
  kubectl -n crypto-prod cp config/daily_setups.json $(kubectl -n crypto-prod get pod -l app.kubernetes.io/name=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/config/daily_setups.json
  ```
* **Récupérer le journal des trades pour un recap Antigravity** :
  ```bash
  kubectl -n crypto-prod cp $(kubectl -n crypto-prod get pod -l app.kubernetes.io/name=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/logs/paper_trades.csv logs/paper_trades.csv
  ```

## Alertes Telegram (local & k3s)

1. Sur Telegram, parle à `@BotFather` → `/newbot` pour obtenir ton **`TELEGRAM_BOT_TOKEN`**.
2. Envoie un premier message (« /start ») à ton nouveau bot, puis récupère ton **`TELEGRAM_CHAT_ID`** (via `@userinfobot` ou en ouvrant `https://api.telegram.org/bot<TOKEN>/getUpdates`).
3. **En local** : copie `.env.example` en `.env`, remplis les deux lignes, puis teste avec :
   ```bash
   trading-bot notify-test
   ```
4. **Sur k3s** : renseigne `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` dans OpenBao sous `secret/data/crypto-trading-bot/production` (synchronisé automatiquement via `ExternalSecret`), puis :
   ```bash
   kubectl -n crypto-prod rollout restart deploy/crypto-trading-bot
   ```
   Tu peux aussi cliquer sur **« Test Telegram »** directement dans le dashboard !
