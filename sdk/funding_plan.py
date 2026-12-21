"""Reference plugin policy. No protocol access or unmasked identifiers."""
def allocate(data):
    rows = data["accounts"]
    ids = [x["ref"] for x in rows]
    balance = [x["available"]-x["reserve_gap"] for x in rows]
    total = sum(balance)
    need = [x["shop_need"] for x in rows]
    result = {"round_id":data["round_id"],"revision":data["revision"],"transfers":[]}
    if total < 0 or not ids:
        return result
    priority = sorted(range(len(ids)),key=lambda i:rows[i].get("payer_rank",-balance[i]))
    late = data.get("target_ref")
    if late:
        target = ids.index(late)
        gap = max(0,need[target]-balance[target])
        for i in priority:
            u=ids[i]
            if i != target and gap:
                amount = min(max(0,balance[i]-need[i]),gap)
                if amount:
                    result["transfers"].append({"from":u,"to":late,"amount":amount})
                    gap -= amount
        return result
    if data["mode"]=="equal":
        amount,extra=divmod(total,len(ids))
        goal=[amount+int(i<extra) for i in range(len(ids))]
    else:
        goal=[0]*len(ids)
        left=total
        for i,n in enumerate(balance):
            goal[i]=min(left,max(n,0),need[i])
            left-=goal[i]
        while left:
            hungry=[i for i in range(len(ids)) if goal[i]<need[i]]
            if not hungry:
                break
            each=max(1,left//len(hungry))
            for i in hungry:
                delta=min(left,each,need[i]-goal[i])
                goal[i]+=delta
                left-=delta
    delta=[n-g for n,g in zip(balance,goal)]
    for i in priority:
        for j in sorted(range(len(ids)),key=lambda x:delta[x]):
            n=min(delta[i],-delta[j])
            if n>0:
                result["transfers"].append({"from":ids[i],"to":ids[j],"amount":n})
                delta[i]-=n
                delta[j]+=n
    return result
