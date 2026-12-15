"""Matched encoders and fold-local fitting primitives."""
import math

import torch
from torch import nn

WIDTH = 64
SEED = 20260916
BATCH = 128
EPOCHS = 9


class Model(nn.Module):
    def __init__(self, arm):
        super().__init__()
        self.arm = arm
        self.project = nn.Linear(16, WIDTH)
        if arm == 'recurrent':
            self.encoder = nn.GRU(WIDTH, WIDTH, num_layers=2, dropout=0.10, batch_first=True)
        elif arm == 'transformer':
            layer = nn.TransformerEncoderLayer(WIDTH, 4, 128, 0.10, batch_first=True)
            self.encoder = nn.TransformerEncoder(layer, 2, enable_nested_tensor=False)
            for block in self.encoder.layers:
                for module in (block.self_attn, block.linear1, block.linear2):
                    for parameter in module.parameters():
                        if parameter.ndim > 1:
                            nn.init.xavier_uniform_(parameter)
            angle = torch.arange(3)[:, None] * torch.exp(
                -math.log(10000) * torch.arange(0, WIDTH, 2) / WIDTH)
            position = torch.stack((angle.sin(), angle.cos()), dim=-1).reshape(3, WIDTH)
            self.register_buffer('position', position, persistent=True)
        else:
            raise ValueError('unknown arm')
        self.head = nn.Sequential(nn.LayerNorm(WIDTH), nn.Linear(WIDTH, 1))

    def forward(self, x):
        if x.ndim != 3 or x.shape[1:] != (3, 16):
            raise ValueError('expected complete three-slot histories')
        x = self.project(x)
        if self.arm == 'recurrent':
            z, _ = self.encoder(x)
        else:
            z = self.encoder(x + self.position)
        return self.head(z[:, -1]).squeeze(-1)


def fit_transform(x):
    if x.dtype != torch.float64 or x.ndim != 3 or x.shape[1:] != (3, 16):
        raise ValueError('invalid raw fit inputs')
    if not torch.isfinite(x).all():
        raise ValueError('nonfinite fit input')
    mean = x.mean(dim=(0, 1))
    scale = x.std(dim=(0, 1), correction=0)
    if not (scale > 0).all():
        raise ValueError('degenerate fit feature')
    return mean, scale


def transform(x, stats):
    if not torch.isfinite(x).all():
        raise ValueError('nonfinite transform input')
    mean, scale = stats
    return ((x - mean) / scale).to(torch.float32)


def optimizer(model):
    return torch.optim.AdamW(model.parameters(), lr=0.0003, weight_decay=0.0001,
                             foreach=False, fused=False)


def criterion(labels):
    if not ((labels == 0) | (labels == 1)).all():
        raise ValueError('nonbinary fit label')
    positives = int((labels == 1).sum())
    negatives = labels.numel() - positives
    if not positives or not negatives:
        raise ValueError('fit labels lack either class')
    return nn.BCEWithLogitsLoss(pos_weight=labels.new_tensor(negatives / positives))


def epoch_order(case_count, epoch):
    if not 1 <= epoch <= EPOCHS:
        raise ValueError('epoch outside release')
    generator = torch.Generator().manual_seed(SEED + epoch)
    return torch.randperm(case_count, generator=generator)


def average_precision(scores, labels):
    if scores.ndim != 1 or scores.shape != labels.shape or not torch.isfinite(scores).all():
        raise ValueError('invalid validation predictions')
    criterion(labels)
    ordered = torch.argsort(scores, descending=True, stable=True)
    s, y = scores[ordered], labels[ordered].to(torch.float64)
    ends = torch.cat((s[:-1] != s[1:], torch.ones(1, device=s.device, dtype=torch.bool)))
    tp = y.cumsum(dim=0)[ends]
    precision = tp / torch.arange(1, len(y) + 1, device=y.device)[ends]
    return float((precision * torch.diff(tp, prepend=tp.new_zeros(1))).sum() / tp[-1])


def choose_epoch(fold_scores):
    if len(fold_scores) != 3 or any(len(row) != EPOCHS for row in fold_scores):
        raise ValueError('incomplete three-fold epoch grid')
    if not all(math.isfinite(value) and 0 <= value <= 1 for row in fold_scores for value in row):
        raise ValueError('invalid selection scores')
    means = [math.fsum(values) / 3 for values in zip(*fold_scores)]
    return means.index(max(means)) + 1
