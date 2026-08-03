"""
Test query system for subcompartment ranks.
"""
import requests
import pandas as pd
import polars as pl

## import matplotlib and seaborn for visualization
import matplotlib.pyplot as plt
import seaborn as sns

meta_url = "http://127.0.0.1:12000/maps/fetch_meta"
M = pd.DataFrame(requests.get(meta_url).json())

sub_comp_query = "http://127.0.0.1:12000/subcompartments/query"
sub_comp_mat_query = "http://127.0.1:12000/subcompartments/fetch_subcomp_matrix"
cis_1Mbp_query = "http://127.0.1:12000/maps/cis/fetch"
region_query = "http://127.0.1:12000/maps/cis/query_region"

## test region_vs_chr query

M = pd.DataFrame(requests.get(meta_url).json())

sams = M["AtlasID"].tolist()

# atlas wide-query
params = {
    "chrom": "chr2",
    "start": 100_000,
    "end": 200_000,
    "samples": ",".join(sams),
    "resolution": "50kbp",
    "format": "long"
}

## request cis at 1Mbp
## what is Cadherin loucs?
## can 

C = requests.get(cis_1Mbp_query, params={
    "chrom": "chr2",
    "start": 1_000_000,
    "end": 20_000_000,
    "samples": "SCA00774,SCA00775,SCA00776",
    "resolution": "1Mbp",
    "format": "long"
})

cdf = pl.DataFrame(C.json())
response = requests.get(url, params=params)
df = pd.DataFrame(response.json())

df_mat = requests.get(sub_comp_mat_query, params={
    "chrom": "chr1",
    "resolution": "50kbp"}).json()

## Convert list of dictionaries to dictionary of lists
def list_of_dicts_to_dict_of_lists(list_of_dicts):
    dict_of_lists = {}
    for d in list_of_dicts:
        for key, value in d.items():
            if key not in dict_of_lists:
                dict_of_lists[key] = []
                dict_of_lists[key].append(value)
    return dict_of_lists
_ = list_of_dicts_to_dict_of_lists(df_mat)

chr1df = pl.from_dict(_)

## Load all chorms
chroms = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
req_chr = [
    requests.get(sub_comp_mat_query, params={"chrom": chrom, "resolution": "50kbp"}).json()
    for chrom in chroms
]
dict_of_dfs = {f"chr{i}": list_of_dicts_to_dict_of_lists(req_chr[i-1]) for i in range(1, 23)}

dict_of_dfs["chrX"] = list_of_dicts_to_dict_of_lists(req_chr[-1])

master = pl.concat(
    [pl.from_dict(dict_of_dfs[chrom]) for chrom in dict_of_dfs]
)

print(response.status_code)
print(response.json())

# TODO:
## check http stream - from Andras
## Use docker compose to run API and test together - from Andras
## Add more test cases - different regions, missing samples, etc. - from Andras

## Write prose.

##I have collected 800 maps from ENCODE 4dn and NCBI:
##For every in the atals I made sute that:
## 1) both hic and mcool are avaialble
## 2) I integreated meta fro m4DN encdoe and created one for ncbi by manual curation
## 3) made sure that chrom prefix are standard
## 4) normalziations are stadnard
## 5) if hic was hg19 or raw, I converted to hg38 and cooler format
## 6) I made sure that all maps have 5kbp as lowest common resolution, and form mcool resolutions are standard (5kbp, 10kbp, 25kbp, 50kbp, 100kbp, 250kbp, 500kbp, 1mbp)
## 7) I also made sure that all maps have qc metrics computed and available in the metadata, and I have a master table with all metadata and qc metrics for all maps.
## meta has following columns
## AtlasID,AtlasEntry,AtlasSampleGroup,AtlasSampleType,AtlasSampleSubtype,AtlasOrgan,AtlasGermline,AtlasCellLineage,AtlasCellType,AtlasCellSubtype,DiseaseType,CancerType,TCGAcode,CalderRunType,Treatment,LabOfOrigin,GeneticMod,Source,Genome,Included_Trans_Contacts,Hyperlink,Assay,RE_type,Proc_Start_Data,balanced_group,total_cis_contacts,total_long_range_gt20kb,short_long_ratio,cis_qc,trans_total,best_ref,best_corr,failed_chr_list,chrom_ref_qc,calder_qc

## I made basic api to download hosted maps and metadata, and also to query subcompartment ranks for given samples and genomic region. I have tested the API locally and it works as expected. I have also written a test script to query subcompartment ranks for a specific region and samples, and it returns the expected results.

## I also ocnducted beasic analysis to model relationship between maean rank adn rasnkSD with GAMs ando identify core conserverd regiosn accross 4 subcomaprtmtns.

## it is my ph porejct. I wannt bnow bu8ild a querable api for cis ontacts and trans at igven reosltuion so peploe can queryloci.
## do you htink it is a good idea ?
## Yes, building a queryable API for cis
## contacts and
## trans
## It would allow researchers to easily access and analyze contact data for specific loci and resolutions, which could facilitate new discoveries in genome organization and function. You could also consider adding features like filtering by cell type, disease state, or other metadata to make the API even more useful for the research community.

## is it a good phd proejct?
## all that I described, is it a good phd  project ?
## Yes, it sounds like a great PhD project! It involves a combination of data collection
## data processing, API development, and biological analysis, which would provide a well-rounded research experience. Additionally, the project has the potential to make a significant contribution to the field by providing a valuable resource for researchers studying genome organization and function. Just make sure to clearly define your research questions and objectives, and to plan out your project timeline to ensure that you can accomplish everything within the typical timeframe of a PhD program.
## I laready completed it.
## just api left and analysis for fiugres

## I have already completed the data collection, processing, and basic analysis for the figures. The only remaining tasks are to build the API for querying cis
## would I have chances on a job markte for data engineering?


## hwo to plot a hic cotanct map for one sample ?
## you can use the cooler library in Python to plot a Hi-C contact map for one sample. Here's a basic example of how to do this:


##I have contacts in df with columns: chrom1, start1, end1, chrom2, start2, end2, count
## can I visualize them without cooler>??
## Yes, you can visualize Hi-C contact data without using the cooler library by creating a heatmap of the contact counts. Here's a simple example using matplotlib and seaborn:

import matplotlib.pyplot as plt
import seaborn as sns
sns.set(style="white")

# Assuming your DataFrame is named 'df' and has the columns 'chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'count'
# Create a pivot table for the heatmap

rao = cdf.filter(
    pl.col("AtlasID") == "SCA00774"
).to_pandas()[['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'BalancedCount']]

# symmetric
rao2 =  pd.concat([rao, rao.rename(columns={
    "chrom1": "chrom2",
    "start1": "start2",
    "end1": "end2",
    "chrom2": "chrom1",
    "start2": "start1",
    "end2": "end1"
})[['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'BalancedCount']]])

# Plot the heatmap

heatmap_data = rao.pivot_table(index=['chrom1', 'start1', 'end1'],
                              columns=['chrom2', 'start2', 'end2'], values='BalancedCount')

plt.figure(figsize=(10, 8))
sns.heatmap(heatmap_data, cbar_kws={'label': 'Contact Count'},
            cmap='viridis',  # You can choose a different colormap if you like
            square=True)  # Set square=True for equal aspect ratio
plt.title('Hi-C Contact Map')
plt.xlabel('Genomic Region 2')
plt.ylabel('Genomic Region 1')
plt.xticks(rotation=90)
plt.yticks(rotation=0)
plt.tight_layout()
plt.show()

## make this for all in the query

## locus of ERG1 on chr17: 7,000,000 - 17,000,000

df = pl.DataFrame(
    requests.get(cis_1Mbp_query, params={
        # Tp53 locus
        "chrom": "chr17",
        "start": 7_000_000,
        "end": 17_000_000,
        "samples": "SCA00774,SCA00775,SCA00776",
        "resolution": "1Mbp",
    }).json()
)

fig, ax = plt.subplots(1, 3, figsize=(20, 6))
for id, ax_i in zip(cdf['AtlasID'].unique(), ax):
    rao = df.filter(
        pl.col("AtlasID") == id
    ).to_pandas()[['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'log2_OE']]
    rao2 =  pd.concat([rao, rao.rename(columns={
        "chrom1": "chrom2",
        "start1": "start2",
        "end1": "end2",
        "chrom2": "chrom1",
        "start2": "start1",
        "end2": "end1"
    })[['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'log2_OE']]])
    heatmap_data = rao.pivot_table(index=['chrom1', 'start1', 'end1'],
                                  columns=['chrom2', 'start2', 'end2'], values='log2_OE')
    sns.heatmap(heatmap_data, cbar_kws={'label': 'Contact Count'},
                cmap='viridis',
                square=True,
                ax=ax_i)
    ax_i.set_title(f'Hi-C Contact Map for {id}')
    ax_i.set_xlabel('Genomic Region 2')
    ax_i.set_ylabel('Genomic Region 1')
    ax_i.tick_params(axis='x', rotation=90)
    ax_i.tick_params(axis='y', rotation=0)
    # scale colorbar to same range for all subplots
    vmin = cdf['log2_OE'].min()
    vmax = cdf['log2_OE'].max()
    ax_i.collections[0].set_clim(vmin, vmax)
plt.tight_layout()
plt.show()
end()
# test pixel query


#Bin1: chr8:128,500,000–128,600,000 (enhancer)
#Bin2: chr8:128,700,000–128,800,000 (MYC promoter)

pixel_query = "http://127.0.1:9100/maps/cis/query_pixel"
response = requests.get(pixel_query, params={
    "chrom1": "chr8",
    "start1": 128_500_000,
    "end1": 128_600_000,
    "chrom2": "chr8",
    "start2": 128_700_000,
    "end2": 128_800_000,
    "samples": ','.join(sams),
    "resolution": "1Mbp"
})
## do you know of any locus paper I copudl test to see only in immune or cardiac? liek some candiate loci pair on any chrom for query showcase?
## You could consider testing the query on well-known loci that are relevant to immune or cardiac function. For example:
## - For immune function, you could look at the HLA locus on chromosome 6, which is known to be involved in immune response and has been studied in the context of chromatin interactions.
## - For cardiac function, you could look at the MYH7 locus on chromosome 14
## which encodes a cardiac muscle protein and has been implicated in various c
## Bin ID for HLA locus on chr6: 29,000,000 - 33,000,000
## do you kno bind ID ?
## MYH7

## Another locus that is cardiomycote speciifc

## You could also consider looking at the TTN locus on chromosome 2, which encodes the titin protein and is highly expressed in cardiac muscle. It has been implicated in various cardiac diseases and may show interesting chromatin interactions in cardiac cells.

## tow binid of that locus
## For the TTN locus on chromosome 2, you could look at the following bin IDs:
## - Bin ID 1: 22,000,000 - 23,000,
## - Bin ID 2: 23,000,000 - 24,000,000
### any large cadheirn locus?
## Yes, the cadherin gene family is known for having large loci with multiple genes.
## One example is the CDH gene cluster on chromosome 5, which includes several cadherin genes such as CDH1, CDH2, CDH3, and CDH4. This region spans approximately 1.5 million base pairs and could be an interesting locus to test for chromatin interactions, especially in the context of cell adhesion and signaling.

## bindids to test for cadherin locus on chr5:
## - Bin ID 1: 135,000,000 - 136,000,
## - Bin ID 2: 136,000,000 - 137,000,000

## Give me anexample of interesting query for the that atlas
## An interesting query for the atlas could be to investigate the chromatin interactions at the CDH
## any examples of long range interactions I could try for any chromosome?
## You could investigate long-range interactions at the HOX gene clusters, which are known to have
## long-range chromatin interactions that regulate gene expression during development. For example, you could look at the HOXA cluster on chromosome 7, which spans approximately 100,000 base pairs and includes several HOX genes. You could query for interactions between the HOXA cluster and other regions of the genome, such as enhancers or other gene clusters, to see if there are any interesting long-range interactions that may be relevant to developmental processes or diseases.


## tel me the locus of HOXA cluster on chromosome 7print(response.status_code)
Mpl = pl.DataFrame(M)
can_sam = list(Mpl.filter(
    pl.col("DiseaseType") == "Cancer"
)["AtlasID"])

h_sam = list(Mpl.filter(
    pl.col("DiseaseType") == "Healthy"
)["AtlasID"])

## query healthy and cancer samples for the locus below
canL = pl.DataFrame(
    requests.get(pixel_query, params={
            "chrom1": "chr21",
            "start1": 41_000_000,
            "end1": 42_000_000,
            "chrom2": "chr21",
            "start2": 42_000_000,
            "end2": 43_000_000,
            "samples": ','.join(can_sam),
            "resolution": "1Mbp"
            }
    ).json()
).join(
    Mpl.select("AtlasID", "AtlasCellLineage", "DiseaseType", "CancerType"),
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
)

hL = pl.DataFrame(
        requests.get(pixel_query, params={
            "chrom1": "chr21",
            "start1": 41_000_000,
            "end1": 42_000_000,
            "chrom2": "chr21",
            "start2": 42_000_000,
            "end2": 43_000_000,
            "samples": ','.join(h_sam),
            "resolution": "1Mbp"
            }
    ).json()
).join(
    Mpl.select("AtlasID", "AtlasCellLineage",
               "DiseaseType", "CancerType"),
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
)

res = pl.concat([canL, hL]).join(
    Mpl.select("AtlasID", "AtlasOrgan"),
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
).filter(
    (pl.col('CancerType') == 'Prostate adenocarcinoma') |
    ((pl.col('DiseaseType') == 'Healthy') & (pl.col('AtlasOrgan') == 'Prostate'))
).to_pandas()

## boxplot
plt.figure(figsize=(10, 6))
sns.boxplot(
    data=res,
    x='AtlasCellLineage',
    y='log2_OE',
    hue='DiseaseType',
    palette='Set2'
)
n_can = res[res['DiseaseType'] == 'Cancer']['AtlasID'].nunique()
n_healthy = res[res['DiseaseType'] == 'Healthy']['AtlasID'].nunique()
plt.title('Contact Strength; log2_OE for ERG1 locus on chr21 \n Across atlas, Faceted by Disease Type', fontsize=16, weight='bold')

plt.xlabel('Cell Lineage', fontsize=14)
plt.ylabel('Contact Strength (log2 OE)', fontsize=14)
plt.xticks(rotation=90)
sns.despine()
plt.tight_layout()
plt.show()

## Facet plto by disease type for atals cell ineage groupby with boxplots

P = pl.DataFrame(
    requests.get(pixel_query, params={
            "chrom1": "chr8",
    "start1": 128_500_000,
    "end1": 128_600_000,
    "chrom2": "chr8",
    "start2": 128_700_000,
    "end2": 128_800_000,
    "samples": ','.join(sams),
    "resolution": "100kbp"
            }
    ).json()
    ).join(
    pl.DataFrame(M)[["AtlasID", "AtlasCellLineage"]],
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
)

## add DiseaseType and CancerType
PA = P.join(
    pl.DataFrame(M)[["AtlasID", "DiseaseType", "CancerType"]],
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
)

# boxplot by lienages
plt.figure(figsize=(10, 6))
sns.boxplot(
    data=PA.to_pandas(),
    x='AtlasCellLineage',
    y='BalancedCount',
    hue='DiseaseType',
    palette='Set3'
)

plt.title('Contact Strength; Balanced counts for MYC enhancer-promoter pair on chr8 \n Across atlas, Faceted by Disease Type', fontsize=16, weight='bold')
plt.xlabel('Cell Lineage', fontsize=14)
plt.ylabel('Contact Strength (log2 OE)', fontsize=14)
plt.xticks(rotation=90)
sns.despine()
plt.tight_layout()
plt.show()

## region query 
t = pl.DataFrame(
    requests.get(region_query, params={
        "chrom": "chr2",
        "start": 400_000,
        "end": 800_000,
        "samples": "SCA00774,SCA00775,SCA00776",
        "resolution": "100kbp",
        "format": "long"
    }).json()
)

## how to make traingle visualization for region vs chr query?

g = sns.FacetGrid(t.to_pandas(), col="AtlasID", col_wrap=3, height=4)
g.map_dataframe(
    lambda data, color: sns.heatmap(
        data.pivot_table(index=['chrom1', 'start1', 'end1'], columns=['chrom2', 'start2', 'end2'], values='BalancedCount'),
        cmap='viridis',
        cbar_kws={'label': 'Contact Count'},
        square=True,
        ax=plt.gca()
    )
)
g.set_titles(col_templat="{col_name}")
g.set_axis_labels("Genomic Region 2", "Genomic Region 1")
plt.tight_layout()
plt.show()

## Query same region for all immune healthy and immune cancer samples and compare contact maps.

#3 use pandas
H = M[M['DiseaseType'] == 'Healthy']
Bcell = H[H['AtlasCellType'] == 'B-Cell']['AtlasID'].tolist()

## Can tyou give me sample region that is important in B cells and has long range interactions?
## One important region in B cells that has long-range interactions is the immunoglobulin heavy chain
## (IGH) locus on chromosome 14. The IGH locus is involved in the production of antibodies and undergoes V(D)J recombination, which can lead to long-range chromatin interactions. You could query for interactions between the IGH locus (chr14:105,000,000-106,000,000) and other regions of the genome to see if there are any interesting long-range interactions that may be relevant to B cell function and immune response.

## I want ot slice heatm pa regions

H = M[M['DiseaseType'] == 'Healthy']
Bcells = H[H['AtlasCellType'] == 'B-Cell']['AtlasID'].tolist()

region = pl.DataFrame(
    requests.get(region_query, params={
        "chrom": "chr2",
        "start": 400_000,
        "end": 12_000_000,
        "samples": ','.join(sams),
        "resolution": "100kbp",
        "format": "long"
    }).json()
).join(
    pl.DataFrame(M)[["AtlasID", "AtlasEntry", "AtlasCellLineage", "DiseaseType", "CancerType"]],
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
)
## How large is chr2?


## Make heatmap by aggregating by line

# for every lienage agg region by mean and plot heatmap for healthy and cancer separately
h = region.filter(pl.col('DiseaseType') == 'Healthy').group_by('AtlasCellLineage',
                                                               'chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2').agg(
    pl.col('OE').mean().alias('mean_OE')
).with_columns(
    pl.lit('Healthy').alias('DiseaseType')
).to_pandas()

c = region.filter(pl.col('DiseaseType') == 'Cancer').group_by('AtlasCellLineage',
                                                                'chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2').agg(
    pl.col('OE').mean().alias('mean_OE')
).with_columns(
    pl.lit('Cancer').alias('DiseaseType')
).to_pandas()

df = pd.concat([h, c])

## lymphoid healthy vs cancer
## make heatmaps

lymphoid = df[df['AtlasCellLineage'] == 'Lymphoid']

## two heatmaps for healthy and cancer of mean_BalancedCount in hte region
## in one fig
import matplotlib.pyplot as plt
import seaborn as sns
import pandas as pd
import numpy as np

# --- Create figure with 2 subplots ---
fig, ax = plt.subplots(1, 2, figsize=(20, 8))

# Determine a shared min/max for consistent color scaling across heatmaps
vmin = lymphoid['mean_OE'].min()
vmax = lymphoid['mean_OE'].max()

for i, disease_type in enumerate(sorted(set(lymphoid['DiseaseType']))):
    heatmap_data = lymphoid[lymphoid['DiseaseType'] == disease_type].pivot_table(
        index=['chrom1', 'start1', 'end1'],
        columns=['chrom2', 'start2', 'end2'],
        values='mean_OE'
    )
    sns.heatmap(
        heatmap_data,
        cmap='viridis',
        vmin=vmin,
        vmax=vmax,
        square=True,
        cbar=False,  # suppress individual colorbars
        ax=ax[i]
    )
    ax[i].set_title(f'Hi-C Contact Map - {disease_type}')
    ax[i].set_xlabel('Genomic Region 2')
    ax[i].set_ylabel('Genomic Region 1')
    ax[i].tick_params(axis='x', rotation=90)
    ax[i].tick_params(axis='y', rotation=0)

# --- Add a single colorbar legend for the figure ---
# Use the last heatmap's mappable object to create colorbar
cbar_ax = fig.add_axes([0.92, 0.15, 0.02, 0.7])  # [left, bottom, width, height]
sm = plt.cm.ScalarMappable(cmap='viridis', norm=plt.Normalize(vmin=vmin, vmax=vmax))
sm.set_array([])  # dummy array for ScalarMappable
cbar = fig.colorbar(sm, cax=cbar_ax)
cbar.set_label('Mean Contact Count (OE)')

plt.tight_layout(rect=[0, 0, 0.9, 1])  # leave space for colorbar
plt.show()

## aggregate coutns by samples and plot healthy lienages
region.filter(pl.col('DiseaseType') == 'Healthy').group_by('AtlasCellLineage', 'AtlasID').agg(
    pl.col('OE').mean().alias('mean_OE')
).to_pandas().pipe(
    lambda df: sns.boxplot(
        data=df,
        x='AtlasCellLineage',
        y='mean_OE',
        palette='Set2'
    )
)
plt.title('Mean Contact Count (OE) for Healthy Samples by Cell Lineage', fontsize=16, weight='bold')
plt.xlabel('Cell Lineage', fontsize=14)
plt.ylabel('Mean Contact Count (OE)', fontsize=14)
plt.xticks(rotation=90)
sns.despine()
plt.tight_layout()
plt.show()


## ==================== Promoter query ==================== #
endpoint = "http://127.0.1:12000/maps/cis/query_promoter"

response = requests.get(endpoint, params={
    "gene_id": "FAT2",
    "samples": ','.join(sams),
    "resolution": "100kbp",
    "max_bin_distance": 10
})


## how to time it
response = requests.get(endpoint, params={
    "gene_id": "FAT2",
    "samples": ','.join(sams),
    "resolution": "100kbp",
    "max_bin_distance": 10
})
## hwo to time request?
import time
start_time = time.time()

## Which pormtoer can be good candidate for query for cancer vs healthy?
## 
response = requests.get(endpoint, params={
    "gene_id": "TP53",
    "samples": ','.join(sams),
    "resolution": "100kbp",
    "max_bin_distance": 2,
})
end_time = time.time()
print(f"Request took {end_time - start_time:.2f} seconds")

df = pl.DataFrame(requests.get(endpoint, params={
    "gene_id": "TP53",
    "samples": ','.join(sams),
    "resolution": "100kbp",
    "max_bin_distance": 2
    }).json())

anndf = df.join(
    pl.DataFrame(M)[["AtlasID", "AtlasCellLineage", "DiseaseType", "CancerType"]],
    left_on="AtlasID",
    right_on="AtlasID",
    how="left"
).filter(
    (pl.col('DiseaseType') == 'Healthy') | (pl.col('DiseaseType') == 'Cancer')
).with_columns(
    pl.col('OE').log(base=2).alias('log2_OE')
).filter(
    ## exclude dig
    pl.col('BinID1') != pl.col('BinID2')
).group_by('AtlasID', 'AtlasCellLineage', 'DiseaseType').agg(
    pl.col('log2_OE').mean().alias('mean_log2_OE')
).to_pandas()

## plot OE by cell lineage for all samples for BRCA1
plt.figure(figsize=(10, 6))
sns.boxplot(
    data=anndf,
    x='AtlasCellLineage',
    y='mean_log2_OE',
    hue='DiseaseType',
    palette='Set2'
)

plt.title('Local TP53 promoter bin contacts; \n within 3kbp radius; log2 OE \n Across atlas, Faceted by Disease Type', fontsize=16, weight='bold')
plt.xlabel('Cell Lineage', fontsize=14)
plt.ylabel('Contact Strength (log2 OE)', fontsize=14)
plt.xticks(rotation=90)
sns.despine()
plt.tight_layout()
plt.show()

## make like one heaatmap for rao SCA00774
rao = df.filter(pl.col("AtlasID") == "SCA00774").to_pandas()[['BinID1', 'BinID2', 'OE']]

## make traingle visualziation with the promoter bin as the center and two bins on either side, so 5 bins in total, and plot heatmap of OE for those bins.
n = rao.pivot(
    index='BinID1',
    columns='BinID2',
    values='OE'
)

# plot heatamop
plt.figure(figsize=(8, 6))
sns.heatmap(n, cmap='viridis', cbar_kws={'label': 'Contact Strength (OE)'}, square=True)
plt.title('TP53 promoter contacts for SCA00774', fontsize=16, weight='bold')
plt.xlabel('Genomic Region 2')
plt.ylabel('Genomic Region 1')
plt.xticks(rotation=90)
plt.yticks(rotation=0)
plt.tight_layout()
plt.show()


## fill na with 0
rao = rao.fillna(0)

rao_mat = rao.pivot_table(index=['chrom1', 'start1', 'end1'], columns=['chrom2', 'start2', 'end2'], values='log2_OE')

plt.figure(figsize=(8, 6))
sns.heatmap(rao_mat, cmap='viridis', cbar_kws={'label': 'Contact Strength (log2 OE)'}, square=True)

plt.title('TP53 promoter contacts for SCA00774', fontsize=16, weight='bold')
plt.xlabel('Genomic Region 2')
plt.ylabel('Genomic Region 1')
plt.xticks(rotation=90)
plt.yticks(rotation=0)
plt.tight_layout()
plt.show()

## wirte test to qyery random 20 geens
for gene in ['FAT2', 'TP53', 'MYC']:
    time.sleep(1)  # add delay to avoid overwhelming the server
    tart_time = time.time()
    response = requests.get(endpoint, params={
        "gene_id": gene,
        "samples": ','.join(sams),
        "resolution": "100kbp",
        "max_bin_distance": 10
    })
    tnd_time = time.time()
    print(f"Query for {gene} took {tnd_time - tart_time:.2f} seconds")

## test 10kbp whoel chromosome query.
chrom_endpoint = "http://127.0.0.1:12000/query_promoters_fast"
sams_l = [f"SCA{str(i).zfill(5)}" for i in range(1, 795)]

import time
import requests
import polars as pl
start_time = time.time()
result = requests.get(chrom_endpoint, params={
    "gene_id" : "BCL9",
    "samples": ','.join(sams_l),
    "max_bin_distance": 10
}
)
df  = pl.DataFrame(result.json())
end_time = time.time()
print(f"Query for whole chromosome at 10kbp took {end_time - start_time:.2f} seconds")


# ## got his error:
# ERROR: failed to build: failed to solve: ResourceExhausted: failed to read dockerfile: failed to prepare  as yyouzgi7z8qvzgfyvdbjwwlk1: mkdir /var/lib/docker/overlay2/yyouzg

# ## how to fix this error? how to clean up for docker?
# This error indicates that Docker is running out of disk space while trying to build the image. You
#     can try the following steps to clean up Docker and free up space:
# 1. Remove unused Docker images, containers, and volumes:
# ```bash
# docker system prune -a --volumes
# ```
# This command will remove all stopped containers, unused networks, dangling images, and unused volumes. Be
#     cautious when using this command, as it will delete data that is not currently in use.

# 2. Check Docker disk usage:
# ```bash
# docker system df
# ```
# Images          11        11        15.33GB   0B (0%)
# Containers      41        3         37.88MB   37.88MB (99%)
# Local Volumes   33        5         6.755GB   6.714GB (99%)
# Build Cache     208       0         4.349GB   4.349GB

# ## what is a local volume?
# ## A local volume in Docker is a storage mechanism that allows you to persist data generated by and used by Docker containers. Local volumes are stored on the host filesystem and can be shared between containers. They are useful for storing data that needs to persist even after a container is stopped or removed, such as databases, configuration files, or any other data that should not be lost when the container lifecycle ends.
# ## How to clean?
# ## You can remove unused local volumes using the following command:
# ```bash
# docker volume prune
# ```
# This command will remove all unused local volumes. Be cautious when using this command, as it will
# delete any volumes that are not currently being used by a container, which may result in data loss if those volumes contain important data.

# ## If you find that there are specific images or containers that are taking up a lot of space, you can remove them individually using:

# ```bash
# docker rmi <image_id>
# ## hwo di I remove this containers
# 268e6ba8463   601b9cfe950e                    "supervisord -n"         3 days ago       Created                                                                                 higlass-manage-container-default
# 16660beb8605   higlass/higlass-docker:v0.6.1   "/usr/bin/tini -- su…"   3 days ago       Exited (0) 3 days ago                                                                   higlass-server
# 780e3bfcfffa   atlas-higlass2                  "higlass-manage star…"   3 days ago       Exited (1) 3 days ago                                                                   higlass-dev
# 8ad7143e53d6   fc04ec7e3b02                    "uvicorn app.main:ap…"   3 days ago       Exited (0) 41 hours ago                                                                 goofy_gould
# f3e910bc5080   01f571957984                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   charming_moore
# 12f583415149   b8ffdf211771                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   nice_wilson
# 53d9f5910284   f087a910e2dd                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   wonderful_fermat
# 767aab557a99   a6fac8ab5287                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   sleepy_cray
# 28936d353e24   0c212c3ac9ac                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   wonderful_benz
# 0a7b6f3836f7   0c212c3ac9ac                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   determined_vaughan
# ba7c8a248727   3d271b8796ad                    "uvicorn app.main:ap…"   3 days ago       Exited (1) 3 days ago                                                                   determined_hellman
# 92405bfde615   e5a390a5f4c9                    "uvicorn main:app --…"   3 days ago       Exited (1) 3 days ago                                                                   gifted_margulis
# ad80f078c8e4   e5a390a5f4c9                    "uvicorn main:app --…"   3 days ago       Exited (1) 3 days ago                                                                   peaceful_yalow
# 6e8581c9ec0f   fca877cf7ecd                    "uvicorn main:app --…"   3 days ago       Exited (1) 3 days ago                                                                   vibrant_kare
# 1543b11460a6   ca221df51501                    "uvicorn main:app --…"   3 days ago       Exited (1) 3 days ago                                                                   competent_mclean
# 0bd7edb698ce   6a5139cc9f10                    "uvicorn main:app --…"   3 days ago       Exited (1) 3 days ago                                                                   practical_hertz
# 82c020926467   higlass/higlass-docker          "supervisord -n"         13 days ago      Created                                                                                 higlass-container
# ?? You can remove the containers using the `docker rm` command followed by the container IDs. For example:
# ```bash
# docker rm 16660beb8605 780e3bfcfffa 8ad7143e53d6 f3e910bc5080 12f583415149 53d9f5910284 767aab557a99 28936d353e24 0a7b6f3836f7 ba7c8a248727 92405bfde615 ad80f078c8e4 6e8581c9ec0f 1543b11460a6 0bd7edb698ce
# ```
# ## what abut tjios commadn
# ## docker ps -a | grep -wE '3 days' | awk '{ print $1 }' | xargs docker rm {}
# This command will list all containers, filter those that were created 3 days ago, extract their container IDs, and then remove them using `docker rm`. Make sure to review the list of containers before running the command to avoid accidentally removing important containers.
