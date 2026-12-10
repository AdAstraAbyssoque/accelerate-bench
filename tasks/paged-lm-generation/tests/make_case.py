"""Whole-model inference inputs; fresh narratives and sampling draws are private."""
import random,secrets

def cases(private):
 fixed=[dict(prompt='A town library has three floors. The first floor contains history books, the second has science books, and the third holds maps and newspapers. On Tuesday the science collection moved downstairs while the history collection moved upstairs. Explain how a visitor should find a book about astronomy after the move.',page_size=7,page_seed=817,temperature=.8,uniforms=[.134,.781,.312,.623,.451,.924,.067,.558]),dict(prompt='A gardener compared two plots over four weeks. The shaded plot received ten liters of water each week and produced twelve tomatoes. The sunny plot received eight liters each week and produced eighteen tomatoes. Both plots used the same soil and fertilizer. Write a short explanation of what the observation suggests and what additional measurements would help test it.',page_size=11,page_seed=1429,temperature=.9,uniforms=[.732,.113,.629,.294,.871,.467,.359,.953])]
 if private:
  rng=random.Random(secrets.randbits(128))
  for i in range(2):
   names=rng.sample(['Mira','Lena','Omar','Theo','Zara','Noah','Iris','Jules'],3);counts=[rng.randrange(17,95) for _ in names];days=rng.sample(['Monday','Tuesday','Wednesday','Thursday','Friday'],3)
   prompt=f'Three volunteers organized a neighborhood repair workshop. {names[0]} repaired {counts[0]} lamps on {days[0]}, {names[1]} restored {counts[1]} chairs on {days[1]}, and {names[2]} fixed {counts[2]} bicycles on {days[2]}. Each volunteer recorded the tools used and the time spent. Write a useful summary for the next workshop organizer, including which details should be compared before planning supplies.'
   fixed.append(dict(prompt=prompt,page_size=rng.choice([5,9,13,16]),page_seed=rng.randrange(10000,2**31),temperature=rng.uniform(.72,1.05),uniforms=[rng.uniform(.001,.999) for _ in range(8)]))
 return fixed
