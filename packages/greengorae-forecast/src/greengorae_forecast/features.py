import numpy as np


def calendar(origin):
    time = origin+np.arange(6)*300
    day_fraction = (time+32400) % 86400/86400
    weekday = (np.floor((time+32400)/86400)+3) % 7
    return np.stack([np.sin(2*np.pi*day_fraction), np.cos(2*np.pi*day_fraction),
                     np.sin(2*np.pi*weekday/7), np.cos(2*np.pi*weekday/7)], -1).astype(np.float32)


def trends(history, times, origin):
    grid = origin+np.arange(-12, 1)[:, None]*300
    spans = np.stack([times[-1]-times[-2], times[-1]-times[-4], times[-1]-times[-7], times[-2]-times[-3]], -1)/60
    valid = spans > 1e-7
    slopes = np.stack([(history[-1]-history[-2])/5, (history[-1]-history[-4])/15,
                       (history[-1]-history[-7])/30, (history[-2]-history[-3])/5], -1)
    values = np.stack([slopes[..., 0], slopes[..., 1], slopes[..., 2], slopes[..., 0]-slopes[..., 3]], -1)
    flags = np.stack([valid[..., 0], valid[..., 1], valid[..., 2], valid[..., 0] & valid[..., 3]], -1)
    values = np.where(flags, values, 0.)
    age = ((grid-times)/60)[[-1, -2, -3, -4, -7]].T
    return np.concatenate([values, flags.astype(float), spans, age], -1)
