"""The frozen M1/F1/Tmulti/direct architecture, with original state-dict names."""
import torch
from torch import nn


def network(inputs):
    return nn.Sequential(nn.Linear(inputs, 64), nn.SiLU(), nn.Linear(64, 64),
                         nn.SiLU(), nn.Linear(64, 1))


class ReferenceModel(nn.Module):
    def __init__(self, sensors):
        super().__init__()
        self.n = sensors
        self.register_buffer("mean", torch.tensor(0.))
        self.register_buffer("scale", torch.tensor(1.))
        self.register_buffer("source_mask", torch.ones(sensors, sensors, dtype=torch.bool))
        self.register_buffer("trend_mean", torch.zeros(sensors, 17))
        self.register_buffer("trend_scale", torch.ones(sensors, 17))
        self.emb = nn.Embedding(sensors, 4)
        self.alloc = nn.Parameter(torch.zeros(sensors, sensors))
        self.rate = nn.Parameter(torch.zeros(sensors, sensors+1))
        self.dnet = network(33)
        self.hnet = network(97)

    def thermal_matrices(self):
        rate = torch.sigmoid(self.rate)*.08
        eye = torch.eye(self.n)
        coupling = rate[:, :self.n]*(1-eye)
        external = rate[:, -1]
        matrix = coupling-torch.diag(coupling.sum(1)+external)
        augmented = torch.zeros(2*self.n, 2*self.n)
        augmented[:self.n, :self.n] = matrix
        augmented[:self.n, self.n:] = eye
        exponential = torch.matrix_exp(augmented)
        ad = exponential[:self.n, :self.n]
        forcing = exponential[:self.n, self.n:]
        return ad, forcing, forcing@external

    def prepare(self):
        self.eval()
        self.requires_grad_(False)
        with torch.inference_mode():
            self.matrices = self.thermal_matrices()
            self.allocation = torch.softmax(self.alloc.masked_fill(~self.source_mask, -1e9), dim=0)

    def forward(self, batch):
        history = (batch["history"]-self.mean)/self.scale
        age = batch["history_age"]
        history_features = torch.stack([history[:, -1], history.mean(1), history[:, -1]-history[:, 0],
                                        age.mean(1)/10, age.amax(1)/10], -1)
        commands = batch["command_history"]
        command_features = torch.cat([commands.mean(1), commands[:, -1]-commands[:, 0]], -1)
        raw = batch["trend_features"]
        normalized = ((raw-self.trend_mean)/self.trend_scale).clamp(-20, 20)
        trend = torch.cat([normalized[..., :4]*raw[..., 4:8], normalized[..., 4:]], -1)
        embedding = self.emb(torch.arange(self.n))[None].expand(len(history), -1, -1)
        state = batch["history"][:, -1]
        ad, forcing, outdoor_map = self.matrices
        result = []
        for step in range(6):
            environment = torch.cat([batch["calendar"][:, step], batch["outdoor"][:, None]/30], -1)
            environment = environment[:, None].expand(-1, self.n, -1)
            shared = [environment, ((state-self.mean)/self.scale)[:, :, None], embedding, age[:, -1, :, None]/10]
            background_input = torch.cat(shared+[history_features, trend], -1)
            source_input = torch.cat(shared+[batch["u_prev"], batch["u_new"], history_features, command_features, trend], -1)
            background = self.dnet(background_input).squeeze(-1)*.2
            source = self.hnet(source_input).squeeze(-1)*.2
            heat = background+source@self.allocation.T
            state = state@ad.T+batch["outdoor"][:, None]*outdoor_map+heat@forcing.T
            result.append(state)
        return torch.stack(result, 1)
