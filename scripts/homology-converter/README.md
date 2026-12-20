# homologyConverterActions

This repository is a prototype to test using GitHub Actions to trigger the automated homology conversion script to run when a .gpml file is changed.

When a new pathway is added  to the /pathways folder, or an existing pathway is modified, the on_gpml_change_auto_homology_conversion.yml file triggers a workflow run.

The workflow run uses the human BridgeDb file currently listed in https://data.bridgedb.org/gene.json (e.g. Hs_Derby_Ensembl_115.bridge), taken from the shared BridgeDb cache (see .github/actions/bridgedb), and sets source.gene.mapping.db in autorun.properties to it.

The line java -jar HomologyMapperAuto-WithDependencies.jar properties/autorun.properties $wpid runs the automated Local Homology Converter (https://github.com/hbasaric/homology.mapper.automated/). The converted pathway will only be committed if the conversion rate is greater than 80%.

Two arguments are provided to the java application; the autorun.properties file which specifies run configurations, as well as the WP ids for the pathways that were changed or added to the /pathways folder. The WP ids are determined by the yml script, in the "Get changed files" step.

All required inputs are contained within this repository (in the /genes and /homology folders).
