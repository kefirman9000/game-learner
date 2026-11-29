"""The AI's 'eyes': the network that turns the 84x84 screens into something it can decide from.

standard: the classic DeepMind Atari network (3 conv layers). Fast, fine for one game or level.
large:    the IMPALA ResNet (Espeholt et al., 2018): 15 conv layers with skip connections. Much
          better at many different levels at once (whole-game mode) and at generalising;
          about 3x the compute, which a GPU handles easily.
"""

from __future__ import annotations

import torch
from torch import nn
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor


class _Residual(nn.Module):
    def __init__(self, ch):
        super().__init__()
        self.c1 = nn.Conv2d(ch, ch, 3, padding=1)
        self.c2 = nn.Conv2d(ch, ch, 3, padding=1)

    def forward(self, x):
        y = self.c1(torch.relu(x))
        y = self.c2(torch.relu(y))
        return x + y


class _Stack(nn.Module):
    def __init__(self, cin, cout):
        super().__init__()
        self.conv = nn.Conv2d(cin, cout, 3, padding=1)
        self.pool = nn.MaxPool2d(3, stride=2, padding=1)
        self.r1, self.r2 = _Residual(cout), _Residual(cout)

    def forward(self, x):
        return self.r2(self.r1(self.pool(self.conv(x))))


class ImpalaCNN(BaseFeaturesExtractor):
    def __init__(self, observation_space, features_dim: int = 256, channels=(16, 32, 32)):
        super().__init__(observation_space, features_dim)
        cin = observation_space.shape[0]
        stacks = []
        for c in channels:
            stacks.append(_Stack(cin, c))
            cin = c
        self.stacks = nn.Sequential(*stacks)
        with torch.no_grad():
            n = self.stacks(torch.zeros(1, *observation_space.shape)).numel()
        self.head = nn.Sequential(nn.Flatten(), nn.ReLU(), nn.Linear(n, features_dim), nn.ReLU())

    def forward(self, obs):
        return self.head(self.stacks(obs))


def policy_kwargs(brain: str) -> dict:
    if brain == "large":
        # ortho_init off: the orthogonal sqrt(2)-gain start that suits the 3-layer network makes the
        # signal grow through each of IMPALA's residual blocks, so some brains started lopsided
        # (always the same choice) and never recovered. PyTorch's standard start keeps it in range.
        # Only affects new brains; saved ones load their own weights.
        return {"features_extractor_class": ImpalaCNN, "features_extractor_kwargs": {"features_dim": 256},
                "ortho_init": False}
    return {}
