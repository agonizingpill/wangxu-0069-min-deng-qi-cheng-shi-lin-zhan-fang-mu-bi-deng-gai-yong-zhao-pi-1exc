"""Estimate lower, matching and upper photometric envelopes using boosting."""
import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from domain.photometry import FEATURES,TARGETS


def fit(profile,rows):
    X=np.array([[row[field] for field in FEATURES] for row in rows])
    query=[[profile[field] for field in FEATURES]]
    estimates={}
    for target in TARGETS:
        actual=[row[target] for row in rows]
        models=[GradientBoostingRegressor(loss="quantile",alpha=alpha,n_estimators=70,max_depth=2,
                                          min_samples_leaf=4,random_state=6901).fit(X,actual)
                for alpha in (.1,.5,.9)]
        # Enforce the physical order for independently estimated quantiles.
        values=sorted(float(model.predict(query)[0]) for model in models)
        estimates[target]=dict(zip(("p10","p50","p90"),values,strict=True))
    return {**estimates,"training_count":len(rows)}
