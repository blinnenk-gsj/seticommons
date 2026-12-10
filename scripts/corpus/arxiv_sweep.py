import urllib.request, urllib.parse, time, json, re, sys, xml.etree.ElementTree as ET
NS={'a':'http://www.w3.org/2005/Atom','x':'http://arxiv.org/schemas/atom'}
terms=['abs:technosignature','abs:technosignatures','abs:SETI','abs:"extraterrestrial intelligence"','abs:"Dyson sphere"','abs:"Dyson spheres"','abs:"Fermi paradox"','abs:"extraterrestrial civilizations"','abs:"extraterrestrial civilization"','abs:"Breakthrough Listen"','abs:"interstellar communication"','abs:"artificial signals"','abs:"alien civilizations"','abs:megastructure','abs:"great filter"','abs:"Drake equation"']
out={}
for t in terms:
    start=0
    while True:
        q=urllib.parse.urlencode({'search_query':t,'sortBy':'submittedDate','sortOrder':'descending','start':start,'max_results':200})
        req=urllib.request.Request('http://export.arxiv.org/api/query?'+q,headers={'User-Agent':'SETICommons-corpus-builder'})
        x=ET.fromstring(urllib.request.urlopen(req,timeout=60).read())
        es=x.findall('a:entry',NS); stop=False
        for e in es:
            pub=e.find('a:published',NS).text[:10]
            if pub<'2024-01-01': stop=True; break
            aid=re.sub(r'v\d+$','',e.find('a:id',NS).text.split('/abs/')[-1])
            out[aid]={'arxiv':aid,'title':' '.join(e.find('a:title',NS).text.split()),'year':int(pub[:4]),'published':pub,
              'authors':[a.find('a:name',NS).text for a in e.findall('a:author',NS)],
              'abstract':' '.join(e.find('a:summary',NS).text.split()),
              'doi':(e.find('x:doi',NS).text if e.find('x:doi',NS) is not None else None),
              'venue':(e.find('x:journal_ref',NS).text if e.find('x:journal_ref',NS) is not None else None),
              'cats':[c.get('term') for c in e.findall('a:category',NS)]}
        print(t,start,len(es),len(out),file=sys.stderr)
        if stop or len(es)<200: break
        start+=200; time.sleep(3.5)
    time.sleep(3.5)
json.dump(list(out.values()),open('arxiv_recent.json','w',encoding='utf-8'),ensure_ascii=False)
print(len(out))
