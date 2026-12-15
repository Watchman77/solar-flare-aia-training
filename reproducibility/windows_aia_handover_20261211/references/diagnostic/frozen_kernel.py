"""SHARP16 version of the frozen 19B2 architecture and input transforms.
Generated from independently preserved executed notebook definitions only.
Changes: magnetic input dimension 15->16 and compact array index sharp16_row.
"""
from pathlib import Path
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import Dataset,DataLoader
from sklearn.metrics import average_precision_score,brier_score_loss,log_loss,roc_auc_score
IMAGE_SIZE=256
BATCH_SIZE=8
NUM_WORKERS=2
AIA_DROPOUT=0.30
SHARP_DROPOUT=0.15
FUSION_DROPOUT=0.30
DEVICE=torch.device('cuda')
EXPECTED_CHANNELS=['aia94','aia131','aia171','aia193','aia211','aia335']

class FusionDataset(Dataset):
    def __init__(self, frame, image_size=IMAGE_SIZE):
        self.df = frame.reset_index(drop=True).copy()
        self.image_size = image_size

    def __len__(self):
        return len(self.df)

    def _load_aia(self, path):
        with np.load(path, allow_pickle=False) as z:
            x = z["x"]
            channels = [str(v) for v in z["channels"].tolist()]

            if x.shape != (512,512,6):
                raise ValueError(f"Unexpected AIA shape {x.shape}: {path}")
            if channels != EXPECTED_CHANNELS:
                raise ValueError(f"AIA channel mismatch {channels}: {path}")
            if not np.isfinite(x).all():
                raise ValueError(f"Nonfinite AIA tensor: {path}")

            x = x.astype(np.float32, copy=False)

        x = np.arcsinh(x / aia_scale.reshape(1,1,6))
        x = (
            x - aia_mean.reshape(1,1,6)
        ) / aia_std.reshape(1,1,6)

        t = torch.from_numpy(x).permute(2,0,1).contiguous()

        if self.image_size != 512:
            t = F.interpolate(
                t.unsqueeze(0),
                size=(self.image_size, self.image_size),
                mode="bilinear",
                align_corners=False,
            ).squeeze(0)

        return t

    def __getitem__(self, idx):
        r = self.df.iloc[idx]

        aia = torch.stack([
            self._load_aia(r["local_tminus288"]),
            self._load_aia(r["local_tminus192"]),
            self._load_aia(r["local_tminus96"]),
        ], dim=0)

        sharp_np = np.asarray(
            X_SHARP[int(r["sharp16_row"])],
            dtype=np.float32,
        ).copy()

        sharp_np = (
            sharp_np - sharp_mean.reshape(1,16)
        ) / sharp_std.reshape(1,16)

        sharp = torch.from_numpy(sharp_np)

        y = torch.tensor(
            float(r["label_48h_final"]),
            dtype=torch.float32,
        )

        return aia, sharp, y, r["target_sample_id"]

def make_loader(frame, shuffle, batch_size=BATCH_SIZE):
    return DataLoader(
        FusionDataset(frame),
        batch_size=batch_size,
        shuffle=shuffle,
        num_workers=NUM_WORKERS,
        pin_memory=True,
        persistent_workers=(NUM_WORKERS > 0),
        drop_last=False,
    )

class ConvBlock(nn.Module):
    def __init__(self, cin, cout, dropout=0.0):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(cin, cout, 3, stride=2, padding=1, bias=False),
            nn.BatchNorm2d(cout),
            nn.GELU(),
            nn.Conv2d(cout, cout, 3, padding=1, bias=False),
            nn.BatchNorm2d(cout),
            nn.GELU(),
            nn.Dropout2d(dropout) if dropout > 0 else nn.Identity(),
        )

    def forward(self, x):
        return self.net(x)

class AIAFrameCNN(nn.Module):
    def __init__(self, embed_dim=256):
        super().__init__()
        self.encoder = nn.Sequential(
            ConvBlock(6, 32, 0.05),
            ConvBlock(32, 64, 0.05),
            ConvBlock(64, 128, 0.10),
            ConvBlock(128, 192, 0.10),
            nn.AdaptiveAvgPool2d(1),
        )
        self.proj = nn.Sequential(
            nn.Flatten(),
            nn.Linear(192, embed_dim),
            nn.GELU(),
            nn.Dropout(AIA_DROPOUT),
        )

    def forward(self, x):
        return self.proj(self.encoder(x))

class AIATemporalBranch(nn.Module):
    def __init__(self, embed_dim=256, hidden_dim=192):
        super().__init__()
        self.frame_encoder = AIAFrameCNN(embed_dim)
        self.gru = nn.GRU(
            input_size=embed_dim,
            hidden_size=hidden_dim,
            num_layers=1,
            batch_first=True,
        )
        self.norm = nn.LayerNorm(hidden_dim)

    def forward(self, x):
        b,t,c,h,w = x.shape
        z = self.frame_encoder(
            x.reshape(b*t,c,h,w)
        ).reshape(b,t,-1)
        _, hlast = self.gru(z)
        return self.norm(hlast[-1])

class SHARPStepEncoder(nn.Module):
    def __init__(self, embed_dim=64):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(16, 64),
            nn.LayerNorm(64),
            nn.GELU(),
            nn.Dropout(SHARP_DROPOUT),
            nn.Linear(64, embed_dim),
            nn.GELU(),
        )

    def forward(self, x):
        return self.net(x)

class SHARPTemporalBranch(nn.Module):
    def __init__(self, step_dim=64, hidden_dim=96):
        super().__init__()
        self.step_encoder = SHARPStepEncoder(step_dim)
        self.gru = nn.GRU(
            input_size=step_dim,
            hidden_size=hidden_dim,
            num_layers=1,
            batch_first=True,
        )
        self.norm = nn.LayerNorm(hidden_dim)

    def forward(self, x):
        b,t,f = x.shape
        z = self.step_encoder(
            x.reshape(b*t,f)
        ).reshape(b,t,-1)
        _, hlast = self.gru(z)
        return self.norm(hlast[-1])

class TemporalAIASHARPFusion(nn.Module):
    def __init__(self):
        super().__init__()
        self.aia = AIATemporalBranch(
            embed_dim=256,
            hidden_dim=192,
        )
        self.sharp = SHARPTemporalBranch(
            step_dim=64,
            hidden_dim=96,
        )
        self.head = nn.Sequential(
            nn.LayerNorm(192 + 96),
            nn.Linear(192 + 96, 128),
            nn.GELU(),
            nn.Dropout(FUSION_DROPOUT),
            nn.Linear(128, 1),
        )

    def forward(self, aia_x, sharp_x):
        za = self.aia(aia_x)
        zs = self.sharp(sharp_x)
        fused = torch.cat([za, zs], dim=-1)
        return self.head(fused).squeeze(-1)

def probability_metrics(y_true, p):
    y_true = np.asarray(y_true, dtype=int)
    p = np.asarray(p, dtype=float)
    return {
        "roc_auc": float(roc_auc_score(y_true, p)),
        "pr_auc": float(average_precision_score(y_true, p)),
        "brier": float(brier_score_loss(y_true, p)),
        "log_loss": float(
            log_loss(
                y_true,
                np.clip(p, 1e-7, 1-1e-7),
                labels=[0,1],
            )
        ),
    }

def predict(model, loader):
    model.eval()
    ys, ps, sids = [], [], []

    for batch_number, (aia, sharp, y, sid) in enumerate(loader, 1):
        aia = aia.to(DEVICE, non_blocking=True)
        sharp = sharp.to(DEVICE, non_blocking=True)

        logits = model(aia, sharp)
        p = torch.sigmoid(logits).cpu().numpy()

        ys.extend(y.numpy().tolist())
        ps.extend(p.tolist())
        sids.extend(list(sid))
        if batch_number % 200 == 0:
            print(f"VALIDATION batches={batch_number}/{len(loader)}", flush=True)

    return (
        np.asarray(ys, dtype=int),
        np.asarray(ps, dtype=float),
        sids,
    )

def train_one_epoch(model, loader, optimizer, criterion, scaler):
    model.train()
    losses = []

    for batch_number, (aia, sharp, y, _) in enumerate(loader, 1):
        aia = aia.to(DEVICE, non_blocking=True)
        sharp = sharp.to(DEVICE, non_blocking=True)
        y = y.to(DEVICE, non_blocking=True)

        optimizer.zero_grad(set_to_none=True)

        with torch.autocast(
            device_type="cuda",
            dtype=torch.float16,
            enabled=(DEVICE.type == "cuda"),
        ):
            logits = model(aia, sharp)
            loss = criterion(logits, y)

        if not torch.isfinite(loss):
            raise RuntimeError("Nonfinite training loss; checkpoint was not advanced.")
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()

        losses.append(float(loss.detach().cpu()))
        if batch_number == 1 or batch_number % 200 == 0:
            print(f"TRAIN batches={batch_number}/{len(loader)} loss={losses[-1]:.6f}", flush=True)

    return float(np.mean(losses))
