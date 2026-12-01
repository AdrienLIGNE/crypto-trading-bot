# ☸️ Déploiement Kubernetes (K3s) pour Crypto Trading Bot

Ce répertoire contient l'ensemble des manifestes Kubernetes pour déployer `crypto-trading-bot` sur le cluster K3s du homelab, avec injection automatisée des secrets via **External Secrets Operator (ESO)** et **OpenBao**, et routage natif **Traefik IngressRoute** protégé par **Authelia ForwardAuth**.

---

## 🏛️ Architecture de Déploiement

```text
                [ Traefik Ingress (Namespace: traefik) ]
                              │ (Ports 80 / 443)
                              ▼ (Host: crypto.home.lab / crypto.adrienperso.com)
            [ IngressRoute: crypto-trading-bot (traefik.io/v1alpha1) ]
                              │ (Middlewares: redirect-to-https + authelia-forward-auth)
                              ▼
                [ Service: crypto-trading-bot (Port 80) ]
                              │
                              ▼
              [ Deployment: crypto-trading-bot (1 pod, Recreate) ]
                              │
         ┌────────────────────┼────────────────────┐
         ▼                    ▼                    ▼
[ ConfigMap ]      [ Secret (ESO/OpenBao) ]  [ PVC: trading-bot-state ]
(BOT_AUTOSTART,    (secret/data/             (2Gi, /app/state:
 BOT_POLL_SECONDS,  crypto-trading-bot/       configs, cache OHLCV,
 TZ, ...)           production)               état & logs trades)
```

---

## 📁 Fichiers Inclus

| Fichier | Rôle |
| :--- | :--- |
| `namespace.yaml` | Namespace dédié `crypto-prod` |
| `externalsecret.yaml` | Synchronisation automatique des secrets OpenBao (`crypto-trading-bot/production`) vers Kubernetes |
| `configmap.yaml` | Paramètres d'environnement non sensibles (`BOT_AUTOSTART`, `BOT_POLL_SECONDS`, `TZ`, etc.) |
| `pvc.yaml` | Volume persistant `trading-bot-state` (2Gi, `ReadWriteOnce`) pour `/app/state` |
| `deployment.yaml` | Pod FastAPI + boucle paper trading (`replicas: 1`, `strategy: Recreate`, probes `/healthz`) |
| `service.yaml` | Exposition interne ClusterIP (port `80` → `8080`) |
| `traefik-middlewares.yaml` | Middlewares Traefik (`redirect-to-https`, `authelia-forward-auth`) |
| `ingressroute.yaml` | Routage natif Traefik sur `crypto.home.lab` et `crypto.adrienperso.com` (TLS Let's Encrypt) |
| `kustomization.yaml` | Déploiement groupé via `kubectl apply -k k8s/` et mapping image GHCR |

---

## 🚀 Prérequis & Procédure de Déploiement

### 1. Appliquer l'infrastructure Homelab (DNS, OpenBao, Tunnel Cloudflare)

Depuis le dépôt `homelab` :
```bash
cd /Users/adrien/WebstormProjects/homelab
make apply-00   # Entrée DNS OPNSense crypto.home.lab
make apply-01   # Policy OpenBao + chemin secret/data/crypto-trading-bot/production
make apply-02   # Public Hostname & CNAME Cloudflare crypto.adrienperso.com
```

### 2. Renseigner les secrets dans OpenBao

Dans l'UI OpenBao (`http://bao.home.lab:8200`) ou en CLI :
- `secret/data/k3s/ghcr` : renseigne `username` (`AdrienLIGNE`) et `token` (PAT GitHub `read:packages`) une seule fois — le `ClusterExternalSecret` `ghcr-secret` créera automatiquement le secret GHCR dans `crypto-prod` (et tout namespace portant le label `app.kubernetes.io/part-of: homelab`).
- `secret/data/crypto-trading-bot/production` : renseigne tes clés optionnelles (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, etc.).

### 3. Déployer avec Kustomize

```bash
export KUBECONFIG="/Users/adrien/WebstormProjects/homelab/kubeconfig"
kubectl apply -k k8s/
kubectl get pods,pvc,externalsecret,secret,ingressroute -n crypto-prod
```

---

## 🛠️ Commandes Utiles en Production

- **Voir les logs en direct** :
  ```bash
  kubectl -n crypto-prod logs -f deploy/crypto-trading-bot
  ```
- **Mettre à jour `daily_setups.json` à chaud** (rechargé automatiquement toutes les 30s) :
  ```bash
  kubectl -n crypto-prod cp config/daily_setups.json \
    $(kubectl -n crypto-prod get pod -l app.kubernetes.io/name=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/config/daily_setups.json
  ```
- **Récupérer le journal des trades pour un recap Antigravity** :
  ```bash
  kubectl -n crypto-prod cp \
    $(kubectl -n crypto-prod get pod -l app.kubernetes.io/name=crypto-trading-bot -o jsonpath='{.items[0].metadata.name}'):/app/state/logs/paper_trades.csv \
    logs/paper_trades.csv
  ```
