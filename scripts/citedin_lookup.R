#' Update Cited In
#'
#' Queries PubMed Central for WPIDs (and "WikiPathways") in full text artcles.
#' Compiles the resulting PMCIDs and updates a citedin.yml file. The last_run
#' date is also stored to be used in subsequent updates.
#' 
#' @param from_date (String) the oldest publication date to search. If left 
#' NULL, then the last_run date is used. Format: YYYY/MM/DD (e.g.,'2008/01/01')
#'
#' @details With a rate limit of one query per second for eutils API, this
#' function takes ~2000 seconds (or 33 min) for 2000 pathways. Should be run
#' quarterly or even annually for best ROI.

library(rvest)
library(xml2)
library(dplyr)
library(magrittr)
library(RJSONIO)
library(yaml)
library(httr)

#' Map PMCIDs to DOIs with the NCBI PMC ID Converter API.
#'
#' @param pmcids character vector of PMCIDs (e.g., "PMC10821526")
#' @return named character vector (names are the PMCIDs) of lower-case DOIs,
#' NA where no DOI is known or the lookup failed
pmc2doi <- function(pmcids){
  dois <- setNames(rep(NA_character_, length(pmcids)), pmcids)
  for (chunk in split(pmcids, ceiling(seq_along(pmcids) / 200))){ # API max: 200 ids
    q <- paste0("https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/",
                "?format=json&tool=wikipathways_citedin&ids=",
                paste(chunk, collapse = ","))
    res <- tryCatch(httr::GET(url = q, config = httr::config(connecttimeout = 60)),
                    error = function(e) NULL)
    if (!is.null(res) && httr::status_code(res) == 200){
      records <- RJSONIO::fromJSON(rawToChar(res$content))[["records"]]
      for (r in records){
        if (!is.null(r[["doi"]]) && r[["pmcid"]] %in% pmcids)
          dois[[r[["pmcid"]]]] <- tolower(r[["doi"]])
      }
    } else {
      warning("PMCID to DOI lookup failed for: ", paste(chunk, collapse = ", "))
    }
    Sys.sleep(1) #API rate limit
  }
  dois
}

#' Search PubMed Central, retrying when NCBI gives no usable answer.
#'
#' @param q (String) the esearch query URL
#' @param waits seconds to wait before each new try
#' @return list of PMC ids (may be empty), or NULL when every try failed
searchPMC <- function(q, waits = c(5, 15, 30, 60)){
  for (try in seq_len(length(waits) + 1)){
    res <- tryCatch(httr::GET(url=URLencode(q),
                              config = httr::config(connecttimeout = 60),
                              httr::timeout(120)),
                    error = function(e) e)
    if (inherits(res, "error")){
      problem <- conditionMessage(res)
    } else {
      body <- tryCatch(rawToChar(res$content), error = function(e) "")
      result <- tryCatch(RJSONIO::fromJSON(body)[["esearchresult"]],
                         error = function(e) NULL)
      if (httr::status_code(res) == 200 && "idlist" %in% names(result))
        return(as.list(result[["idlist"]]))
      problem <- paste0("HTTP ", httr::status_code(res), ", ",
                        gsub("\\s+", " ", substr(body, 1, 300)))
    }
    cat(sprintf("  try %i failed: %s\n", try, problem))
    if (try <= length(waits)) Sys.sleep(waits[try])
  }
  NULL
}

#' Write the cited-in list to the YAML file, sorted by key.
writeCitedIn <- function(ci.yml, ci.path){
  ci.yml <- ci.yml[sort(names(ci.yml))] #keep sorted
  write("---", ci.path, append = F)
  write(yaml::as.yaml(ci.yml), ci.path, append = T)
  write("---", ci.path, append = T)
}

updateCitedIn<-function(from_date=NULL, batch_size=500){
  ci.path = './downstream/citedin_lookup.yml'
  ci.yml = yaml::read_yaml(ci.path)

  if(is.null(from_date))
    from_date = ci.yml$last_run

  wpid.list = list.dirs("./pathways",FALSE,FALSE) # c("WP4725")
  skipped <- c()
  failed.in.a.row <- 0
  for (i in seq_along(wpid.list)){
    p <- wpid.list[i]
    q = paste0('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc&term=wikipathways+AND+',
               p,'+AND+(',from_date,'[pdat]:3000[pdat])&retmode=json')
    ids <- searchPMC(q)
    if (is.null(ids)){
      skipped <- c(skipped, p)
      failed.in.a.row <- failed.in.a.row + 1
      if (failed.in.a.row >= 5)
        stop("PubMed Central search failed for 5 pathways in a row, giving up")
      cat(sprintf("%s skipped\n", p))
    } else {
      failed.in.a.row <- 0
      cat(sprintf("%s cited in %i articles\n", p, length(ids)))
    }
    ids.len <- length(ids)
    if(ids.len > 0){
      pmcids <- lapply(ids, function(id) list(link=paste0("PMC",id)))
      novel.pmcids <- setdiff(unlist(pmcids),unlist(ci.yml[[p]]))
      if(length(novel.pmcids) > 0){
        # skip PMCIDs of articles already listed by their DOI
        known.links <- tolower(unlist(lapply(ci.yml[[p]], function(x) x$link)))
        dois <- pmc2doi(novel.pmcids)
        known.doi <- !is.na(dois) & dois %in% known.links
        if (any(known.doi))
          cat(sprintf("  already listed by DOI: %s\n",
                      paste(names(dois)[known.doi], dois[known.doi], sep = " = ", collapse = ", ")))
        novel.pmcids <- novel.pmcids[!known.doi]
      }
      if(length(novel.pmcids) > 0){
        novel.yml <- list()
        for (n in novel.pmcids){
          # collect metadata
          md.query <- paste0("https://www.ncbi.nlm.nih.gov/pmc/oai/oai.cgi?verb=GetRecord&identifier=oai:pubmedcentral.nih.gov:",gsub("PMC","", n),"&metadataPrefix=pmc_fm")
          md.source <- xml2::read_html(md.query,
                                       options = c("RECOVER", "NOERROR")) 
          year <- md.source %>%
            rvest::html_node(xpath=".//year") %>%
            rvest::html_text()
          article_title <- md.source %>%
            rvest::html_node(xpath=".//article-title") %>%
            rvest::html_text()
          t <- paste0(article_title, " (",year,")")
          novel.yml[[length(novel.yml) + 1]] <- list(link=n, title=t)
          Sys.sleep(1) #API rate limit
        }
        ci.yml[[p]] <- c(ci.yml[[p]], novel.yml)
      }
    }
    Sys.sleep(1) #API rate limit

    # save progress after each batch; last_run is left unchanged so that an
    # interrupted run does not make the next run skip unprocessed pathways
    if (i %% batch_size == 0 && i < length(wpid.list)){
      writeCitedIn(ci.yml, ci.path)
      cat(sprintf("saved after %i of %i pathways\n", i, length(wpid.list)))
    }
  }

  # keep the old last_run when pathways were skipped, so that the next run
  # searches the same period again
  if (length(skipped) == 0){
    ci.yml$last_run = format(Sys.time(), "%Y/%m/%d")
  } else {
    cat(sprintf("::warning::PubMed Central search failed for %i pathways, last_run not updated: %s\n",
                length(skipped), paste(skipped, collapse = ", ")))
  }
  writeCitedIn(ci.yml, ci.path)
}
                       
# Run the function when called by GH Action:
updateCitedIn()
