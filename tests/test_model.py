import numpy as np
from supply_optimizer.data import make_case,scenario
from supply_optimizer.model import solve,metrics

def test_conservation_and_capacity():
    c=make_case(plants=2,warehouses=3,products=3,weeks=4)
    p=solve(c,time_limit=10)
    previous=np.concatenate([c.initial_stock[:,:,None],p.inventory[:,:,:-1]],axis=2)
    np.testing.assert_allclose(previous+p.shipments.sum(axis=0)+p.lost-p.inventory,c.demand,atol=1e-5)
    assert np.all((p.shipments*c.hours[:,None,:,None]).sum(axis=(1,2))<=c.capacity+1e-5)
    assert np.all(p.inventory.sum(axis=1)<=c.storage[:,None]+1e-5)
    assert np.all(p.lost<=c.demand+1e-5)
    np.testing.assert_allclose(p.active,np.round(p.active),atol=1e-5)
    assert np.isclose(metrics(c,p)['total_cost'],p.objective)

def test_flexible_sourcing_and_outage():
    c=scenario(make_case(plants=2,warehouses=3,products=3,weeks=4),'plant_outage')
    b=solve(c,incumbent_only=True,time_limit=10,mip_gap=0)
    p=solve(c,time_limit=10,mip_gap=0)
    assert p.objective<=b.objective+1e-5
    assert np.allclose(p.shipments[0,:,:,1:3],0,atol=1e-5)
    for w,plant in enumerate(c.incumbent):
        assert np.allclose(b.shipments[np.arange(2)!=plant,w],0,atol=1e-5)
