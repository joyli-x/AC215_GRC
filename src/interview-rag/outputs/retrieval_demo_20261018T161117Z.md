# Retrieval demo (2026-10-18T16:12:12+00:00)
Models: gemini-2.5-flash (generation), gemini-embedding-001 (768-d). Bank: 1000 questions, version questions-v1.
Vector DB: {'backend': 'chromadb', 'collection': 'interview-questions-v1', 'count': 1000, 'data_version': 'questions-v1', 'data_hash': 'b4a0781473baaa94'}.

## Input
- JD: Data Scientist - Algorithms, Community Support — Airbnb (Source: https://careers.airbnb.com/positions/8031901?gh_jid=8031901, fetched 2026-10-14 from the public Greenhouse Job Board API) Overview Airbnb was born in 2007 …
- Resume: # Jordan Lee jordan.lee@example.com | (555) 010-0142 | Springfield, USA | jordanlee.example.com *Fictional sample résumé for testing. All people, companies and numbers are invented.* ## …

## Step 1: Gemini extracts a profile
- role: Data Scientist - Algorithms, Community Support → families ['data_scientist'], seniority entry
- competencies: LLM/ML model development and deployment; Data exploration and insight generation; Cross-functional collaboration and communication; Product-oriented mindset; Strategic thinking for scalable solutions
- resume anchors: Brightpath Grocery - Data Analyst Intern; Cedar Health Network - Analytics Intern; Dining Hall Demand Forecasting - Data Science Practicum; Course Review Explorer - Personal project
- gaps to probe: Lack of explicit LLM expertise and experience, which is a core requirement.; Limited experience in deploying ML models to production environments at scale.; Insufficient industry experience (internships vs. 2+ years required) and absence of Master's/PhD.; Demonstrating comfort with ambiguity and strategic thinking in complex, high-impact projects.

## Step 2: three query texts are embedded (weights 0.5 / 0.3 / 0.2)
1. Target role: Data Scientist - Algorithms, Community Support Role families: data_scientist Critical job tasks: Implement advanced techniques to automate LLM evaluation; Scale high-quality synthetic datasets for LLM training and evaluation; Build LLM/ML models to understand customer issues and identify improvements; …
2. Candidate resume evidence: Brightpath Grocery - Data Analyst Intern: Analyzed an A/B test of a $2 delivery-fee discount across 40K orders, automated weekly operations report with Python and SQL, built a customer churn dashboard in Looker, wrote dbt models, and …
3. Behavioral gaps to probe: Lack of explicit LLM expertise and experience, which is a core requirement.; Limited experience in deploying ML models to production environments at scale.; Insufficient industry experience (internships vs. 2+ years required) and absence of Master's/PhD.; Demonstrating …

## Step 3: retrieved context (top 20 of 20 after the role filter)

ChromaDB vs in-memory cosine on the same query vectors: same question set = True, 395 questions, max difference 1.56e-06.

| # | score | semantic | role | type | question (first 20 words) |
|---|---|---|---|---|---|
| 1 | 0.688 | 0.683 | data_scientist | role_experience | A manager asks you to “use machine learning to reduce customer churn.” What do you ask before you touch any … |
| 2 | 0.684 | 0.678 | data_scientist | resume_deep_dive | Walk me through a data science project from the original business question to what happened after it was delivered. What … |
| 3 | 0.671 | 0.659 | data_scientist | role_experience | When a randomized test isn’t possible, how do you estimate the effect of a change? |
| 4 | 0.669 | 0.653 | data_scientist | behavioral | Tell me about a time you recommended against building a model, or replaced one with something simpler. |
| 5 | 0.669 | 0.656 | data_scientist | behavioral | Tell me about an experiment whose result surprised you or the team. How did you check it before you reported … |
| 6 | 0.667 | 0.649 | data_scientist | role_experience | Before you commit weeks to a project, how do you judge whether it is worth doing? |
| 7 | 0.662 | 0.644 | data_scientist | situational | How would you design an A/B test for a change to a sign-up page? Talk me through the decisions you … |
| 8 | 0.661 | 0.643 | data_scientist | role_experience | A product team wants to stop a test early because the new version is ahead after three days. What do … |
| 9 | 0.512 | 0.638 | generic | behavioral | Tell us about a time you had to define a problem, collect and analyze the data, and draw a conclusion. … |
| 10 | 0.512 | 0.630 | generic | behavioral | Discuss a time you stepped into a challenging situation, took charge, fostered collaboration and achieved quality results. |
| 11 | 0.510 | 0.624 | generic | behavioral | What are your standards of success in your job? |
| 12 | 0.508 | 0.621 | generic | behavioral | Tell us about a time you were part of a project for which you had a better idea or resolution … |
| 13 | 0.507 | 0.622 | generic | behavioral | Tell us about an instance when you played an integral role in helping a team (or work group) recover and … |
| 14 | 0.507 | 0.619 | generic | behavioral | Tell us about a time you were able to create agreement and shared purpose from a scenario/situation in which all … |
| 15 | 0.506 | 0.618 | generic | behavioral | Describe a disappointing team experience. What could have done to prevent it? |
| 16 | 0.505 | 0.619 | generic | behavioral | When getting to know a new place, how do you go about seeking to understand it, its culture, its strengths … |
| 17 | 0.505 | 0.615 | generic | behavioral | Tell us about a specific time you worked to improve internal and external communications with stakeholders. How did you balance … |
| 18 | 0.505 | 0.622 | generic | behavioral | By providing examples, convince us that you can adapt to a wide variety of people, situations, and environments. |
| 19 | 0.504 | 0.621 | generic | behavioral | How do you ensure that all stakeholders have a voice in process of enacting new standards and practices? Can you … |
| 20 | 0.504 | 0.621 | generic | behavioral | Please describe the ways you have promoted diversity, equity, and inclusion in your current or previous position(s). |

## Step 4: Gemini selects from the retrieved candidates (cannot rewrite them)

- retrieval rank 2: Walk me through a data science project from the original business question to what happened after it was delivered. What was your part?
  - why: This question is a 'resume_deep_dive' type, which is preferred. It allows the candidate to walk through a complete data science project, demonstrating their understanding of the full lifecycle from business question to delivery. This directly probes their 'Product-oriented mindset' and 'Strategic thinking for scalable solutions' competencies, and can indirectly assess their experience with 'LLM/ML model development and deployment' and 'production environments'.
- retrieval rank 1: A manager asks you to “use machine learning to reduce customer churn.” What do you ask before you touch any data?
  - why: This 'role_experience' question effectively probes the candidate's 'Product-oriented mindset' and 'Strategic thinking for scalable solutions'. It assesses their ability to frame problems, ask critical business questions, and think beyond just the technical solution, which is crucial for an entry-level Data Scientist. It also helps gauge their comfort with ambiguity.
- retrieval rank 3: When a randomized test isn’t possible, how do you estimate the effect of a change?
  - why: This 'role_experience' question directly addresses a noted gap in the candidate's profile: 'Experience with observational causal inference'. It assesses their understanding of statistical methods beyond A/B testing, which is vital for 'Data exploration and insight generation' and making data-driven decisions in complex scenarios.
- retrieval rank 12: Tell us about a time you were part of a project for which you had a better idea or resolution than the leader of the project. How did you go about sharing that idea without undermining the leader? Can you provide specific details about the project?
  - why: This behavioral question directly targets the 'Cross-functional collaboration and communication' competency, which is a top requirement for the role. It assesses the candidate's ability to navigate differing opinions, influence without authority, and communicate ideas effectively within a team, which is essential for working with Product, Design, Engineering, and Operations partners.

Coverage: The selected questions cover key aspects of the Data Scientist role. Question 1 ('Walk me through a data science project...') allows for a deep dive into the candidate's practical experience, leveraging a specific resume anchor (Dining Hall Demand Forecasting) to assess end-to-end project ownership, model development, and business impact. Question 2 ('A manager asks you to “use machine learning to reduce customer churn.” What do you ask...') probes the candidate's problem-framing abilities, product mindset, and strategic thinking, ensuring they can define problems effectively before diving into solutions. Question 3 ('When a randomized test isn’t possible, how do you estimate the effect of a change?') directly addresses a specified gap in the candidate's profile regarding observational causal inference, assessing their statistical rigor. Finally, Question 4 ('Tell us about a time you were part of a project for which you had a better idea...') focuses on 'Cross-functional collaboration 

Timings (s): [{'kind': 'generate', 'seconds': 16.05}, {'kind': 'embed', 'seconds': 10.29}, {'kind': 'generate', 'seconds': 27.78}]

Full prompts and raw model responses are in the matching .json file.
